"""Rebuilds the network state from telemetry.

The twin runs the same equations as the simulator but never reads the simulator itself. What an
operator knows (sites, map, subscriptions, commands given) comes from the configuration; everything
else is estimated. Scheduled events, true health, traffic settings and random numbers are out of
reach by construction: the twin gets an `Observation` and nothing more.
"""

from __future__ import annotations

import copy
from collections import deque
from dataclasses import dataclass, field

import numpy as np
from scipy.special import log_ndtr, ndtr, ndtri

from backend.controllers.base import Observation
from backend.simulation.base_station import BaseStations, BSMode
from backend.simulation.channel import (
    distance_3d,
    line_of_sight,
    sinr_linear,
    spectral_efficiency,
)
from backend.simulation.config import InterferenceEvent, SimulationConfig
from backend.simulation.engine import SUBCARRIERS_PER_PRB, SimulationEngine
from backend.simulation.failure_injection import LogEntry
from backend.simulation.units import FloatArray, db_to_linear, dbm_to_watt

HEALTH_WINDOW = 30  # samples for the wear trend
MODES = {m.name.lower(): m for m in BSMode}
PRIOR_MBPS = 5.0  # weight of the network-wide demand level against that of a single cell
SINR_TOLERANCE_DB = 3.0  # smaller shortfalls are within the error of the channel estimate
MIN_LOAD = 0.05  # below this a station carries too little traffic to judge its capacity
MEAN_LEG_M = 200.0  # assumed remaining distance of a walking device in its current direction


@dataclass
class Conditions:
    """Stands in for the simulator's fault injector: the present as estimated, held constant."""

    health: FloatArray
    health_slope: FloatArray  # per second, 0 or negative
    backhaul_factor: FloatArray
    demand: FloatArray  # per device, relative to the subscribed rate
    interference_w: FloatArray  # per device, from unexplained SINR shortfalls
    synced_s: float = 0.0
    failures: dict[int, float] = field(default_factory=dict)  # assumed: station -> time

    def step(self, time_s: float, stations: BaseStations) -> list[LogEntry]:
        elapsed = time_s - self.synced_s
        stations.health[:] = np.clip(self.health + self.health_slope * elapsed, 0, 1)
        stations.sensed_health[:] = stations.health
        stations.backhaul_factor[:] = self.backhaul_factor
        for index, at in self.failures.items():
            if time_s + 1e-9 >= at:
                stations.mode[index] = BSMode.FAILED
        return []

    def traffic_multiplier(self, position: FloatArray) -> FloatArray:
        return self.demand

    def interferers(self) -> list[InterferenceEvent]:
        return []


class TwinEngine(SimulationEngine):
    """The simulator's equations, run on estimated conditions."""

    conditions: Conditions
    # Path loss by tick, shared by all options tried in the same possible future: devices move and
    # shadowing changes in the same way whatever the network does
    paths: dict[int, FloatArray] | None = None

    def _path_loss_db(self, points: FloatArray, shadowing: FloatArray) -> FloatArray:
        if self.paths is None:
            return super()._path_loss_db(points, shadowing)
        if self.tick not in self.paths:
            self.paths[self.tick] = super()._path_loss_db(points, shadowing)
        return self.paths[self.tick]

    def _external_interference_w(self, points: FloatArray) -> FloatArray:
        return self.conditions.interference_w.copy()


class StateManager:
    def __init__(self, config: SimulationConfig, seed: int) -> None:
        """`config` is what the twin believes about the network; its events are ignored."""
        plain = config.model_dump()
        plain["events"] = []
        plain["radio"]["loss_map"] = None  # like a real twin, it has only a formula
        # Not known to an operator: the demand is measured instead
        plain["traffic"].update(scale=1.0, daily_amplitude=0.0)
        plain["overload"]["enabled"] = False
        known = SimulationConfig.model_validate(plain)
        engine = TwinEngine(known)  # the seed is needed for the map only
        engine.config = known.model_copy(update={"seed": seed})
        n, m = len(engine.stations), len(engine.devices)
        engine.conditions = Conditions(np.ones(n), np.zeros(n), np.ones(n), np.ones(m), np.zeros(m))
        engine.injector = engine.conditions  # type: ignore[assignment]
        self.engine = engine
        self.recalibrating = False
        self._futures: dict[int, TwinEngine] = {}
        self.time_s: float | None = None
        radio = known.radio
        self._gain_db = (
            engine.stations.antenna_gain_dbi + radio.array_gain_db + radio.ue_antenna_gain_dbi
        )
        self._per_subcarrier_db = 10 * np.log10(SUBCARRIERS_PER_PRB * radio.num_prb)
        self._index = {name: i for i, name in enumerate(engine.stations.ids)} | {"": -1}
        self._health: deque[FloatArray] = deque(maxlen=HEALTH_WINDOW)
        self._shadow = np.zeros((m, n))  # expected shadowing of every link
        self._shadow_var = np.ones((m, n))  # 0: just measured, 1: nothing known
        self._shortfall_db = np.zeros(m)
        self.measured_load = np.zeros(n)  # smoothed
        self._offered = np.zeros(n)
        self._subscribed = np.zeros(n)
        self._capacity = np.ones(n)  # real capacity relative to what the twin would expect
        self._waking_since = np.full(n, np.nan)
        self._lost_since = np.full(m, np.nan)
        self._loss: FloatArray = np.zeros((m, n))
        self._sigma: FloatArray = np.ones((m, n))

    # --- synchronisation ------------------------------------------------------------------

    def sync(self, seen: Observation) -> None:
        first = self.time_s is None
        dt = seen.time_s - self.time_s if self.time_s is not None else 1.0
        self.time_s = seen.time_s
        self._futures.clear()
        self.engine.tick = round(seen.time_s / self.engine.config.time_step_s)
        self._sync_stations(seen)
        moved = self._sync_devices(seen, dt, first)
        self._sync_radio(seen, moved)
        self._sync_capacity(seen)
        self._sync_demand(seen)
        self.engine.conditions.synced_s = seen.time_s

    def _gain(self, normal: float) -> float:
        """Weight of the newest sample; higher while the twin is catching up."""
        return max(normal, 0.5) if self.recalibrating else normal

    def _sync_stations(self, seen: Observation) -> None:
        table, bs, now = seen.base_stations, self.engine.stations, self.engine.conditions
        bs.mode[:] = [MODES[s] for s in table["state"]]
        bs.tx_power_dbm[:] = table["tx_power_dbm"]
        bs.cell_offset_db[:] = table["cell_offset_db"]
        bs.relay_via[:] = [self._index[v] for v in table["backhaul_relay"]]
        now.backhaul_factor = (
            np.asarray(table["backhaul_capacity_mbps"]) * 1e6 / bs.backhaul_capacity_bps
        )

        waking = bs.mode == BSMode.WAKING
        self._waking_since[~waking] = np.nan
        self._waking_since[waking & np.isnan(self._waking_since)] = seen.time_s
        elapsed = np.nan_to_num(seen.time_s - self._waking_since)
        bs.wake_remaining_s[:] = np.where(waking, np.maximum(bs.wake_delay_s - elapsed, 0), 0)

        reading = np.asarray(table["health_reading"], dtype=float)
        if self._health:  # a silent sensor keeps its last value
            reading = np.where(np.isfinite(reading), reading, self._health[-1])
        self._health.append(np.nan_to_num(reading, nan=1.0))
        now.health, now.health_slope = self._health_trend()
        bs.health[:] = now.health

        utilisation = np.asarray(table["resource_utilisation"], dtype=float)
        self.measured_load += self._gain(0.1) * (utilisation - self.measured_load)
        overhead = self.engine.config.radio.control_overhead_activity
        usable = bs.available_prb(self.engine.config.radio.num_prb, self.engine.config.health)
        share = table["resource_utilisation"] * usable / self.engine.config.radio.num_prb
        bs.activity = np.where(bs.active, overhead + (1 - overhead) * share, 0.0)

    def _health_trend(self) -> tuple[FloatArray, FloatArray]:
        """Level and slope; the slope counts only if it is clearly beyond sensor noise."""
        past = np.stack(self._health)
        recent = past[-10:].mean(axis=0)
        k = len(past)
        if k < 10:
            return recent, np.zeros(past.shape[1])
        x = np.arange(k) - (k - 1) / 2
        slope = x @ past / (x @ x)
        fitted = past.mean(axis=0) + slope * x[-1]
        error = self.engine.config.health.health_sensor_noise / np.sqrt(x @ x)
        real = slope < -4 * error
        return np.clip(np.where(real, fitted, recent), 0, 1), np.where(real, slope, 0.0)

    def _sync_devices(self, seen: Observation, dt: float, first: bool) -> FloatArray:
        table, ue = seen.devices, self.engine.devices
        position = np.column_stack([table["x_m"], table["y_m"]])
        step = np.zeros_like(position) if first else position - ue.position
        ue.position = position
        ue.velocity = step / dt
        ue.speed = np.asarray(table["speed_mps"], dtype=float).copy()
        ue.queue_bits = np.asarray(table["queue_mbit"], dtype=float) * 1e6
        ue.traffic_on = np.asarray(table["offered_traffic_mbps"]) > 0
        ue.serving = np.array([self._index[s] for s in table["base_station_id"]], dtype=np.int64)
        ue.candidate[:] = -1
        ue.candidate_s[:] = 0.0
        lost = ue.serving < 0
        self._lost_since[~lost] = np.nan
        self._lost_since[lost & np.isnan(self._lost_since)] = seen.time_s
        wait = self.engine.config.association.reattach_delay_s
        elapsed = np.nan_to_num(seen.time_s - self._lost_since)
        ue.reattach_s = np.where(lost, np.maximum(wait - elapsed, 0), 0.0)
        return np.asarray(np.hypot(*step.T))

    def _sync_radio(self, seen: Observation, moved: FloatArray) -> None:
        """Measures the shadowing of the serving link; that of the others fades into the unknown
        as the device moves on."""
        engine, bs, ue = self.engine, self.engine.stations, self.engine.devices
        topo, height = engine.topology, engine.config.devices.height_m
        distance = distance_3d(ue.position, bs.position, bs.height_m - height)
        los = line_of_sight(ue.position, bs.position, topo.buildings, topo.rooftop)
        model = engine.propagation
        self._loss = model.path_loss_db(distance, los, np.zeros_like(distance))
        enabled = engine.config.radio.shadowing_enabled
        self._sigma = np.where(los, model.los_sigma, model.nlos_sigma) if enabled else 0 * distance

        rho = np.exp(-moved[:, None] / model.decorrelation[None, :])
        self._shadow *= rho
        self._shadow_var = 1 - (1 - self._shadow_var) * rho**2
        rsrp = np.asarray(seen.devices["rsrp_dbm"], dtype=float)
        rows = np.flatnonzero((ue.serving >= 0) & np.isfinite(rsrp))
        cell = ue.serving[rows]
        power = bs.effective_tx_power_dbm(engine.config.health) + self._gain_db
        excess = power[cell] - self._per_subcarrier_db - rsrp[rows] - self._loss[rows, cell]
        sigma = self._sigma[rows, cell]
        self._shadow[rows, cell] = np.divide(excess, sigma, out=0 * excess, where=sigma > 0)
        self._shadow_var[rows, cell] = 0.0

        # SINR below what the known cells explain points to interference from elsewhere
        received = np.where(
            bs.active, dbm_to_watt(power - self._loss) * self._mean_shadow_factor(), 0.0
        )
        zero = np.zeros(len(ue))
        expected = sinr_linear(
            received, ue.serving, bs.activity, zero, engine.noise_w,
            engine.config.radio.interference_enabled,
        )  # fmt: skip
        measured = np.asarray(seen.devices["sinr_db"], dtype=float)
        known = np.isfinite(measured) & (expected > 0)
        gap = np.zeros(len(ue))
        gap[known] = 10 * np.log10(expected[known]) - measured[known]
        weight = self._gain(0.2)
        self._shortfall_db += weight * (gap - self._shortfall_db)
        rise = db_to_linear(np.clip(self._shortfall_db - SINR_TOLERANCE_DB, 0, 40)) - 1
        signal = received[np.arange(len(ue)), np.maximum(ue.serving, 0)]
        floor = np.divide(signal, expected, out=np.full(len(ue), engine.noise_w), where=known)
        engine.conditions.interference_w = rise * floor

    def _sync_capacity(self, seen: Observation) -> None:
        """Recalibrates capacity: the traffic carried at the measured SINR takes a known amount of
        radio resources. If the station reports a larger share as busy, it has less to give than
        expected, for example because of wear that its sensors miss."""
        engine, ue, bs = self.engine, self.engine.devices, self.engine.stations
        radio, n = engine.config.radio, len(bs)
        sinr_db = np.asarray(seen.devices["sinr_db"], dtype=float)
        sinr = db_to_linear(np.where(np.isfinite(sinr_db), sinr_db, -np.inf))
        rate = spectral_efficiency(sinr, radio) * radio.prb_bandwidth_khz * 1e3
        carried = np.asarray(seen.devices["throughput_mbps"], dtype=float) * 1e6
        needed = np.divide(carried, rate, out=np.zeros(len(ue)), where=rate > 0)
        on = ue.serving >= 0
        needed_by = np.bincount(ue.serving[on], needed[on], minlength=n)
        busy = np.asarray(seen.base_stations["resource_utilisation"], dtype=float)
        expected = radio.num_prb * (1 - engine.config.health.max_resource_loss * (1 - bs.health))
        known = bs.active & (busy > MIN_LOAD) & (needed_by > 0)
        ratio = np.divide(needed_by, busy * expected, out=np.ones(n), where=known)
        weight = np.where(known, self._gain(0.1), 0.0)
        self._capacity += weight * (np.clip(ratio, 0.2, 2.0) - self._capacity)
        self._capacity[bs.mode == BSMode.FAILED] = 1.0  # repaired equipment starts afresh
        bs.resource_fraction[:] = self._capacity

    def _sync_demand(self, seen: Observation) -> None:
        """Demand relative to the subscribed rates of the sending devices, cell by cell."""
        ue, n = self.engine.devices, len(self.engine.stations)
        on = ue.serving >= 0
        offered = np.asarray(seen.devices["offered_traffic_mbps"], dtype=float)
        sending = np.where(ue.traffic_on, ue.on_rate_bps / 1e6, 0.0)
        weight = self._gain(0.1)
        cells = ue.serving[on]
        for total, part in ((self._offered, offered), (self._subscribed, sending)):
            total += weight * (np.bincount(cells, part[on], minlength=n) - total)
        network = self._offered.sum() / max(self._subscribed.sum(), 1e-9)
        level = (self._offered + PRIOR_MBPS * network) / (self._subscribed + PRIOR_MBPS)
        self.engine.conditions.demand = np.where(on, level[np.maximum(ue.serving, 0)], network)

    def copy(self) -> StateManager:
        """Independent copy, for evaluations that run while the original keeps following."""
        return copy.deepcopy(self, {id(self.engine): self.engine.clone(), id(self._futures): {}})

    def expected_power(self) -> tuple[FloatArray, FloatArray]:
        """Of every link: the level that decides on the serving cell (dB), and the expected
        received power (W). Zero for stations that are off."""
        engine, bs = self.engine, self.engine.stations
        power = bs.effective_tx_power_dbm(engine.config.health) + self._gain_db
        level = power + bs.cell_offset_db - self._loss - self._sigma * self._shadow
        received = dbm_to_watt(power - self._loss) * self._mean_shadow_factor()
        return np.asarray(level), np.where(bs.active, received, 0.0)

    # --- possible presents ----------------------------------------------------------------

    def future(self, member: int) -> TwinEngine:
        """Like `sample`, but shared until the next sync: clone it before running it."""
        if member not in self._futures:
            world = self.sample(member)
            world.paths = {}
            self._futures[member] = world
        return self._futures[member]

    def sample(self, member: int) -> TwinEngine:
        """One state that fits the observations, with its own future randomness.

        The same `member` gives the same state and randomness until the next sync, so that
        candidate actions can be compared under equal conditions.
        """
        twin = self.engine.clone(reseed=member)
        assert isinstance(twin, TwinEngine)
        rng = np.random.default_rng([self.engine.config.seed, self.engine.tick, member, 1])
        twin.shadowing = self._draw_shadowing(rng)

        ue, mobility = twin.devices, twin.mobility
        walking = mobility.waypoint & (np.hypot(*ue.velocity.T) > 1e-9)
        pace = np.maximum(np.hypot(*ue.velocity.T), 1e-9)
        leg = rng.exponential(MEAN_LEG_M, len(ue))
        target = ue.position + ue.velocity * (leg / pace)[:, None]
        ue.waypoint = np.where(walking[:, None], np.clip(target, 0, mobility.bounds), ue.position)
        ue.pause_s[:] = 0.0
        return twin

    def _least_shadowing(self) -> FloatArray:
        """A device would have left its cell for a clearly stronger one. So whatever is unknown
        about the other links, none of them is that strong."""
        bs, ue, config = self.engine.stations, self.engine.devices, self.engine.config
        power = bs.effective_tx_power_dbm(config.health) + self._gain_db + bs.cell_offset_db
        level = power - self._loss  # without shadowing
        rows, cell = np.arange(len(ue)), np.maximum(ue.serving, 0)
        own = (level - self._sigma * self._shadow)[rows, cell]
        limit = own + config.association.handover_hysteresis_db
        least = np.divide(
            level - limit[:, None], self._sigma, out=np.full_like(level, -np.inf),
            where=self._sigma > 0,
        )  # fmt: skip
        least[(ue.serving < 0), :] = -np.inf
        least[:, ~bs.active] = -np.inf
        least[rows, cell] = -np.inf
        return np.asarray(least)

    def _draw_shadowing(self, rng: np.random.Generator) -> FloatArray:
        """From the normal distribution of each link, cut off at the least possible value."""
        spread = np.sqrt(self._shadow_var)
        safe = np.maximum(spread, 1e-6)
        # The upper tail keeps its precision, so work with that
        tail = ndtr(-(self._least_shadowing() - self._shadow) / safe)
        uniform = rng.uniform(1e-12, 1, size=spread.shape)
        return np.asarray(self._shadow - spread * ndtri(np.maximum(uniform * tail, 1e-300)))

    def _mean_shadow_factor(self) -> FloatArray:
        """Expected gain (linear) from shadowing under the same distribution."""
        spread = np.maximum(np.sqrt(self._shadow_var), 1e-6)
        b = self._sigma * np.log(10) / 10
        a = (self._least_shadowing() - self._shadow) / spread
        shift = log_ndtr(-(a + b * spread)) - log_ndtr(-a)
        return np.asarray(np.exp(-b * self._shadow + (b * spread) ** 2 / 2 + shift))
