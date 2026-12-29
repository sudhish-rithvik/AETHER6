"""Deterministic fixed-step simulation engine."""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from .base_station import BaseStations, BSMode
from .channel import (
    PropagationModel,
    distance_3d,
    line_of_sight,
    noise_power_w,
    sinr_linear,
    spectral_efficiency,
)
from .config import AnyEvent, FailureEvent, SimulationConfig
from .energy import PowerModel
from .failure_injection import FailureInjector, LogEntry, begin_wake
from .loss_map import load_for
from .metrics import MetricsAccumulator
from .mobility import MobilityModel
from .scheduler import estimate_latency, schedule
from .telemetry import TelemetryCollector, TelemetrySample
from .topology import Topology, build_topology, place_devices
from .traffic import generate_arrivals, initialise_traffic, profile_factor
from .units import BoolArray, FloatArray, IntArray, dbm_to_watt, linear_to_db, watt_to_dbm
from .user_equipment import Devices, update_association

SUBCARRIERS_PER_PRB = 12
OVERLOAD_TRIP = "overload_trip"
STREAMS = ("topology", "placement", "mobility", "traffic", "shadowing", "fading", "sensors")


@dataclass(frozen=True)
class TickResult:
    """Everything measured during one tick, covering [time_s - dt, time_s)."""

    time_s: float
    dt: float
    arrived_bits: FloatArray
    served_bits: FloatArray
    lost_bits: FloatArray
    latency_s: FloatArray
    sinr: FloatArray
    rsrp_dbm: FloatArray
    serving: IntArray
    service_ok: BoolArray
    qos_ok: BoolArray
    handover: BoolArray
    dropped: BoolArray
    previous_serving: IntArray
    prb_utilisation: FloatArray
    available_prb: FloatArray
    backhaul_utilisation: FloatArray
    power_w: FloatArray


class SimulationEngine:
    """Owns the whole network state and advances it one tick at a time.

    Each source of randomness has its own generator and consumes the same number of draws on
    every tick regardless of what controllers do. Two runs with the same seed and events but
    different controllers therefore share trajectories, traffic and fading, which allows paired
    comparisons.
    """

    def __init__(self, config: SimulationConfig) -> None:
        self.config = config
        self.rng = _streams(np.random.SeedSequence(config.seed))
        topo = config.topology
        self.topology: Topology = build_topology(topo, self.rng["topology"])
        classes = [topo.small if small else topo.macro for small in self.topology.is_small]
        self.stations = BaseStations.create(
            config.base_station_ids, self.topology.sites.copy(), self.topology.is_small, classes
        )
        count = sum(c.count for c in config.devices.classes.values())
        position = place_devices(config.devices, count, self.topology, self.rng["placement"])
        self.devices = Devices.create(config.devices, position)
        self.mobility = MobilityModel(config.devices, self.devices, self.topology)
        self.mobility.initialise(self.devices, self.rng["mobility"])
        initialise_traffic(self.devices, self.rng["traffic"])
        self.propagation = PropagationModel(config.radio, classes)
        self.power_model = PowerModel(classes)
        self.loss_map = (
            load_for(config.radio.loss_map, self.topology, config.radio.carrier_frequency_ghz)
            if config.radio.loss_map
            else None
        )
        self.noise_w = noise_power_w(config.radio)
        self.shadowing = self.rng["shadowing"].normal(size=(count, len(self.stations)))
        self.injector = FailureInjector(self.stations.ids)
        for event in config.events:
            self.injector.add(event)
        self.overload_s = np.zeros(len(self.stations))  # time saturated, net of rest
        self.tick = 0
        self.log: list[LogEntry] = []
        self.telemetry = TelemetryCollector(config)
        self.metrics = MetricsAccumulator(config, self.stations.ids)

    @property
    def time_s(self) -> float:
        return self.tick * self.config.time_step_s

    @property
    def finished(self) -> bool:
        return self.tick >= self.config.num_steps

    # --- main loop ------------------------------------------------------------------------

    def step(self) -> TelemetrySample | None:
        """Advance one tick; returns a telemetry sample when a collection interval completes."""
        dt = self.config.time_step_s
        now = self.time_s
        bs, ue = self.stations, self.devices

        self.log += self.injector.step(now, bs)
        if self.tick > 0:
            self._advance_wake_ups(now, dt)
            moved = self.mobility.step(ue, self.rng["mobility"], dt)
            innovation = self.rng["shadowing"].normal(size=self.shadowing.shape)
            self.shadowing = self.propagation.advance_shadowing(self.shadowing, moved, innovation)

        mean_rx_w = self._mean_received_power_w()
        rsrp_dbm = watt_to_dbm(mean_rx_w / (SUBCARRIERS_PER_PRB * self.config.radio.num_prb))
        association = update_association(
            ue,
            rsrp_dbm,
            usable=bs.active,
            graceful=bs.mode == BSMode.SLEEPING,
            cell_offset_db=bs.cell_offset_db,
            config=self.config.association,
            dt=dt,
        )
        multiplier = profile_factor(self.config.traffic, now) * self.injector.traffic_multiplier(
            ue.position
        )
        arrived = generate_arrivals(ue, multiplier, self.rng["traffic"], dt)

        radio = self.config.radio
        activity = np.where(bs.active, np.maximum(bs.activity, radio.control_overhead_activity), 0)
        received_w = mean_rx_w * self._fading()
        sinr = sinr_linear(
            received_w,
            ue.serving,
            activity,
            self._external_interference_w(ue.position),
            self.noise_w,
            radio.interference_enabled,
        )
        prb_rate = spectral_efficiency(sinr, radio) * radio.prb_bandwidth_khz * 1e3

        # Data buffered at a cell that disappeared is lost; after a handover it is forwarded
        stranded = np.where(association.dropped, ue.queue_bits, 0.0)
        backlog = ue.queue_bits - stranded + arrived
        available_prb = bs.available_prb(radio.num_prb, self.config.health)
        backhaul_bps = bs.available_backhaul_bps()
        interruption = min(self.config.association.handover_interruption_s / dt, 1.0)
        result = schedule(
            backlog,
            ue.serving,
            prb_rate,
            ue.priority,
            available_prb,
            backhaul_bps,
            dt,
            self.config.scheduler.policy,
            airtime=np.where(association.handover, 1 - interruption, 1.0),
        )
        remaining = backlog - result.served_bits
        overflow = np.maximum(remaining - ue.buffer_bits, 0.0)
        ue.queue_bits = remaining - overflow

        attached = ue.serving >= 0
        service_ok = attached & (prb_rate > 0) & (backhaul_bps[np.maximum(ue.serving, 0)] > 0)
        latency = estimate_latency(
            service_ok,
            ue.serving,
            ue.queue_bits,
            result.served_bits,
            ue.packet_bits,
            prb_rate,
            available_prb,
            result,
            backhaul_bps,
            bs.total_backhaul_delay_s(),
            self.config.scheduler.processing_delay_ms / 1e3,
            self.config.scheduler.max_latency_ms / 1e3,
            dt,
        )
        required = np.minimum(ue.min_throughput_bps * dt, backlog)
        qos_ok = service_ok & (result.served_bits >= required * (1 - 1e-9))
        qos_ok &= np.nan_to_num(latency, nan=np.inf) <= ue.max_latency_s

        share = result.prb_utilisation * available_prb / radio.num_prb
        overhead = radio.control_overhead_activity
        bs.activity = np.where(bs.active, overhead + (1 - overhead) * share, 0.0)
        radiated_w = dbm_to_watt(bs.effective_tx_power_dbm(self.config.health)) * bs.activity

        self._overload(result.prb_utilisation, now, dt)
        self.tick += 1
        rows = np.arange(len(ue))
        tick = TickResult(
            time_s=self.time_s,
            dt=dt,
            arrived_bits=arrived,
            served_bits=result.served_bits,
            lost_bits=stranded + overflow,
            latency_s=latency,
            sinr=sinr,
            rsrp_dbm=np.where(attached, rsrp_dbm[rows, np.maximum(ue.serving, 0)], np.nan),
            serving=ue.serving.copy(),
            service_ok=service_ok,
            qos_ok=qos_ok,
            handover=association.handover,
            dropped=association.dropped,
            previous_serving=association.previous,
            prb_utilisation=result.prb_utilisation,
            available_prb=available_prb,
            backhaul_utilisation=result.backhaul_utilisation,
            power_w=self.power_model.power_w(bs.mode, radiated_w),
        )
        self.metrics.add(tick, ue)
        return self.telemetry.add(tick, bs, ue, self.rng["sensors"])

    def run(self, on_sample: Callable[[TelemetrySample], None] | None = None) -> None:
        while not self.finished:
            sample = self.step()
            if sample is not None and on_sample is not None:
                on_sample(sample)

    # --- controls -------------------------------------------------------------------------
    # These are the only ways to act on the network. Controllers in later phases use them too.

    def inject(self, event: AnyEvent) -> None:
        """Add an event at run time. It takes effect at the next tick if its time has passed."""
        self.injector.add(event)

    def sleep_station(self, bs_id: str) -> None:
        index = self._index(bs_id)
        if self.stations.mode[index] != BSMode.ACTIVE:
            raise ValueError(f"{bs_id} is not active")
        self.stations.mode[index] = BSMode.SLEEPING
        self._note("bs_sleeping", bs_id)

    def wake_station(self, bs_id: str) -> None:
        index = self._index(bs_id)
        if self.stations.mode[index] != BSMode.SLEEPING:
            raise ValueError(f"{bs_id} is not sleeping")
        self.log += begin_wake(self.stations, index, self.time_s)

    def set_tx_power(self, bs_id: str, power_dbm: float) -> None:
        index = self._index(bs_id)
        low, high = self.stations.min_tx_power_dbm[index], self.stations.max_tx_power_dbm[index]
        if not low <= power_dbm <= high:
            raise ValueError(f"{bs_id} transmit power must be within [{low}, {high}] dBm")
        self.stations.tx_power_dbm[index] = power_dbm
        self._note("tx_power_set", bs_id, f"{power_dbm:g} dBm")

    def set_resource_fraction(self, bs_id: str, fraction: float) -> None:
        if not 0 <= fraction <= 1:
            raise ValueError("resource fraction must be within [0, 1]")
        self.stations.resource_fraction[self._index(bs_id)] = fraction
        self._note("resource_fraction_set", bs_id, f"{fraction:g}")

    def set_cell_offset(self, bs_id: str, offset_db: float) -> None:
        if not -24 <= offset_db <= 24:
            raise ValueError("cell offset must be within [-24, 24] dB")
        self.stations.cell_offset_db[self._index(bs_id)] = offset_db
        self._note("cell_offset_set", bs_id, f"{offset_db:g} dB")

    def relay_backhaul(self, bs_id: str, via_id: str | None) -> None:
        """Carry a station's traffic over a neighbour's backhaul; None returns to its own link."""
        index = self._index(bs_id)
        via = -1 if via_id is None else self._index(via_id)
        relays = self.stations.relay_via
        if via >= 0:
            if via == index:
                raise ValueError(f"{bs_id} cannot relay through itself")
            if self.stations.relay_capacity_bps[index] <= 0:
                raise ValueError(f"{bs_id} has no relay link")
            if relays[via] >= 0 or (relays == index).any():
                raise ValueError("a relay chain may have only one hop")
        relays[index] = via
        self._note("backhaul_relayed", bs_id, via_id or "own link")

    def clone(self, reseed: int | None = None, forget_future: bool = False) -> SimulationEngine:
        """Independent copy of the current state, with empty history and metrics.

        By default the copy replays the exact future of this engine. That is an oracle: a digital
        twin evaluating actions must pass `forget_future=True` and a `reseed`, so that it knows
        neither the scheduled events nor the upcoming random draws.
        """
        shared = (
            self.config, self.topology, self.propagation, self.power_model, self.mobility,
            self.loss_map,
        )  # fmt: skip
        memo: dict[int, object] = {id(x): x for x in shared}
        memo[id(self.telemetry)] = TelemetryCollector(self.config)
        memo[id(self.metrics)] = MetricsAccumulator(self.config, self.stations.ids)
        memo[id(self.log)] = []
        twin = copy.deepcopy(self, memo)
        if forget_future:
            twin.injector.forget_future(twin.stations)
        if reseed is not None:
            twin.rng = _streams(np.random.SeedSequence([self.config.seed, self.tick, reseed]))
        return twin

    def coverage_map(self, columns: int) -> dict[str, Any]:
        """Best server and mean SINR on a grid, at the current load.

        Leaves out shadowing and fading, which exist only along device paths. The map therefore
        shows the average pattern, and single devices can differ from it by several dB.
        """
        topo, bs, radio = self.topology, self.stations, self.config.radio
        cell = topo.width_m / columns
        rows = max(round(topo.height_m / cell), 1)
        x = (np.arange(columns) + 0.5) * cell
        y = (np.arange(rows) + 0.5) * topo.height_m / rows
        points = np.column_stack([np.tile(x, rows), np.repeat(y, columns)])
        silent = np.zeros((len(points), len(bs)))
        received = self._received_power_w(self._path_loss_db(points, silent))
        subcarriers = SUBCARRIERS_PER_PRB * radio.num_prb
        covered = received.max(axis=1) >= dbm_to_watt(self.config.association.min_rsrp_dbm) * (
            subcarriers
        )
        server = np.where(covered, received.argmax(axis=1), -1)
        activity = np.where(bs.active, np.maximum(bs.activity, radio.control_overhead_activity), 0)
        sinr = sinr_linear(
            received,
            server,
            activity,
            self._external_interference_w(points),
            self.noise_w,
            radio.interference_enabled,
        )
        return {
            "columns": columns,
            "rows": rows,
            "server": server,
            "sinr_db": np.where(covered, linear_to_db(sinr), np.nan),
        }

    # --- helpers --------------------------------------------------------------------------

    def _index(self, bs_id: str) -> int:
        try:
            return self.stations.ids.index(bs_id)
        except ValueError:
            raise ValueError(f"unknown base station {bs_id!r}") from None

    def _note(self, kind: str, target: str, detail: str = "") -> None:
        self.log.append(LogEntry(self.time_s, kind, target, detail))

    def _advance_wake_ups(self, now: float, dt: float) -> None:
        bs = self.stations
        waking = bs.mode == BSMode.WAKING
        ready = waking & (bs.wake_remaining_s <= 1e-9)
        bs.wake_remaining_s[waking] -= dt
        for index in np.flatnonzero(ready):
            bs.mode[index] = BSMode.ACTIVE
            bs.wake_remaining_s[index] = 0.0
            self.log.append(LogEntry(now, "bs_active", bs.ids[index]))

    def _overload(self, load: FloatArray, now: float, dt: float) -> None:
        limits, bs = self.config.overload, self.stations
        if not limits.enabled:
            return
        saturated = bs.active & (load >= limits.load_threshold)
        self.overload_s = np.where(saturated, self.overload_s + dt, self.overload_s - dt)
        self.overload_s = np.where(bs.active, np.maximum(self.overload_s, 0), 0)
        for index in np.flatnonzero(self.overload_s >= limits.time_to_trip_s - 1e-9):
            station = bs.ids[index]
            self.overload_s[index] = 0
            self.log.append(LogEntry(now + dt, OVERLOAD_TRIP, station))
            self.metrics.overload_trips += 1
            self.injector.add(
                FailureEvent(
                    type="bs_failure", target=station, time_s=now + dt, duration_s=limits.restart_s
                )
            )

    def _mean_received_power_w(self) -> FloatArray:
        """Received power (devices, sites) before fast fading; 0 for silent stations."""
        return self._received_power_w(self._path_loss_db(self.devices.position, self.shadowing))

    def _path_loss_db(self, points: FloatArray, shadowing: FloatArray) -> FloatArray:
        if self.loss_map is not None:
            return self.loss_map.at(points)
        bs, topo = self.stations, self.topology
        distance = distance_3d(points, bs.position, bs.height_m - self.config.devices.height_m)
        los = line_of_sight(points, bs.position, topo.buildings, topo.rooftop)
        return self.propagation.path_loss_db(distance, los, shadowing)

    def _received_power_w(self, loss: FloatArray) -> FloatArray:
        bs, radio = self.stations, self.config.radio
        gains = bs.antenna_gain_dbi + radio.array_gain_db + radio.ue_antenna_gain_dbi
        rx_dbm = bs.effective_tx_power_dbm(self.config.health) + gains - loss
        return np.where(bs.active, dbm_to_watt(rx_dbm), 0.0)

    def _fading(self) -> FloatArray | float:
        radio = self.config.radio
        if not radio.fading_enabled:
            return 1.0
        k = radio.fading_diversity_order
        return self.rng["fading"].gamma(k, 1 / k, size=self.shadowing.shape)

    def _external_interference_w(self, points: FloatArray) -> FloatArray:
        total = np.zeros(len(points))
        cls = self.config.topology.small
        for source in self.injector.interferers():
            site = np.array([[source.position.x_m, source.position.y_m]])
            topo = self.topology
            open_air = np.zeros((1, len(topo.buildings)), dtype=bool)
            los = line_of_sight(points, site, topo.buildings, open_air)
            height = np.array([source.height_m - self.config.devices.height_m])
            distance = distance_3d(points, site, height)
            model = PropagationModel(self.config.radio, [cls])
            loss = model.path_loss_db(distance, los, np.zeros_like(distance))
            gain = self.config.radio.ue_antenna_gain_dbi
            total += dbm_to_watt(source.power_dbm + gain - loss)[:, 0]
        return total


def _streams(sequence: np.random.SeedSequence) -> dict[str, np.random.Generator]:
    children = sequence.spawn(len(STREAMS))
    return {
        name: np.random.Generator(np.random.PCG64(s))
        for name, s in zip(STREAMS, children, strict=True)
    }
