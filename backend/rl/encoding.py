"""What a learned policy sees and what it can do. Shared by training and by the controller."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from backend.controllers.base import Action, Observation
from backend.controllers.risk import Weights
from backend.simulation.config import SimulationConfig
from backend.simulation.units import BoolArray, FloatArray

INTERVAL_S = 10  # between two decisions, as for the unified controller
STATES = ("active", "sleeping", "waking", "failed")
FEATURES = (
    *STATES, "load", "load_trend", "health", "health_trend", "power_over_nominal", "cell_offset",
    "backhaul", "relayed", "relaying", "devices", "critical_devices", "target_met", "served",
    "data_lost",
)  # fmt: skip
KINDS = (
    "sleep", "wake", "shift_devices", "move_all_devices", "undo_shift", "relay", "undo_relay",
    "more_power", "nominal_power",
)  # fmt: skip
SHIFT_DB, MAX_SHIFT_DB, DRAIN_DB = 2.0, 4.0, -24.0


def action_count(stations: int) -> int:
    return 1 + stations * len(KINDS)  # 0: do nothing


@dataclass
class View:
    stations: FloatArray  # (stations, features)
    mask: BoolArray  # (actions,): what the network would accept and what makes sense now


class Encoder:
    """Follows the telemetry of one run. Knows the configuration, but nothing beyond telemetry."""

    def __init__(self, config: SimulationConfig) -> None:
        topo = config.topology
        classes = [topo.macro] * topo.num_macro + [topo.small] * topo.num_small
        self.ids = config.base_station_ids
        self.nominal = np.array([c.tx_power_dbm for c in classes])
        self.maximum = np.array([c.max_tx_power_dbm for c in classes])
        self.backhaul = np.array([c.backhaul_capacity_mbps for c in classes])
        self.can_relay = np.array([c.relay_capacity_mbps > 0 for c in classes])
        self.past: deque[tuple[FloatArray, FloatArray]] = deque(maxlen=30)
        self.near: list[list[int]] = []
        self.seen: Observation | None = None

    def update(self, seen: Observation) -> None:
        table = seen.base_stations
        health = np.asarray(table["health_reading"], dtype=float)
        if self.past:
            health = np.where(np.isfinite(health), health, self.past[-1][1])
        load = np.asarray(table["resource_utilisation"], dtype=float)
        self.past.append((load, np.nan_to_num(health, nan=1.0)))
        if not self.near:
            position = np.column_stack([table["x_m"], table["y_m"]])
            gap = np.hypot(*(position[:, None] - position[None]).transpose(2, 0, 1))
            self.near = [[int(j) for j in np.argsort(gap[i]) if j != i] for i in range(len(gap))]
        self.seen = seen

    def neighbours(self) -> FloatArray:
        """Row-normalised weights of the three nearest stations."""
        n = len(self.ids)
        weights = np.zeros((n, n))
        for i, near in enumerate(self.near):
            weights[i, near[:3]] = 1 / max(len(near[:3]), 1)
        return weights

    def view(self) -> View:
        assert self.seen is not None
        table, devices = self.seen.base_stations, self.seen.devices
        n = len(self.ids)
        state = np.array(table["state"])
        load = np.stack([p[0] for p in self.past])
        health = np.stack([p[1] for p in self.past])
        recent, before = slice(-5, None), slice(None, max(len(load) - 5, 1))
        power = np.asarray(table["tx_power_dbm"], dtype=float)
        offset = np.asarray(table["cell_offset_db"], dtype=float)
        relays = list(table["backhaul_relay"])
        capacity = np.asarray(table["backhaul_capacity_mbps"], dtype=float) / self.backhaul
        relayed = np.array([bool(v) for v in relays])
        relaying = np.array([name in relays for name in self.ids])

        # Each device counts for its cell; one without a cell counts for the nearest station
        cell = np.array([self.ids.index(s) if s else -1 for s in devices["base_station_id"]])
        x = np.column_stack([devices["x_m"], devices["y_m"]])
        sites = np.column_stack([table["x_m"], table["y_m"]])
        nearest = ((x[:, None] - sites[None]) ** 2).sum(-1).argmin(1)
        owner = np.where(cell >= 0, cell, nearest)
        count = np.bincount(owner, minlength=n)

        def share(values: np.ndarray, default: float) -> FloatArray:
            total = np.bincount(owner, np.asarray(values, dtype=float), minlength=n)
            return np.divide(total, count, out=np.full(n, default), where=count > 0)

        offered = np.asarray(devices["offered_traffic_mbps"], dtype=float)
        throughput = np.asarray(devices["throughput_mbps"], dtype=float)
        stations = np.column_stack([
            *((state == s).astype(float) for s in STATES),
            load[recent].mean(0), load[recent].mean(0) - load[before].mean(0),
            health[recent].mean(0), 5 * (health[recent].mean(0) - health[before].mean(0)),
            (power - self.nominal) / 3, offset / 24, capacity, relayed, relaying,
            count * n / max(len(cell), 1) / 2, share(devices["priority"] == 0, 0.0),
            share(throughput >= 0.95 * offered, 1.0), share(devices["service_available"], 1.0),
            share(devices["packet_loss_ratio"], 0.0),
        ]).astype(float)  # fmt: skip

        active = state == "active"
        mask = np.zeros((n, len(KINDS)), dtype=bool)
        others = np.array([sum(active[j] for j in near[:6]) for near in self.near])
        mask[:, 0] = active & (others >= 2) & ~relaying & ~relayed
        mask[:, 1] = state == "sleeping"
        mask[:, 2] = active & (offset > -MAX_SHIFT_DB) & (offset <= 0)
        mask[:, 3] = active & (offset > DRAIN_DB)
        mask[:, 4] = offset != 0
        mask[:, 5] = (
            active & self.can_relay & ~relayed & ~relaying & (capacity < 0.5)
            & [self._relay(i, active, capacity, relayed) is not None for i in range(n)]
        )  # fmt: skip
        mask[:, 6] = relayed
        mask[:, 7] = active & (power < self.maximum)
        mask[:, 8] = active & (power != self.nominal)
        return View(stations, np.concatenate([[True], mask.ravel()]))

    def _relay(
        self, i: int, active: BoolArray, capacity: FloatArray, relayed: BoolArray
    ) -> int | None:
        good = (j for j in self.near[i][:3] if active[j] and capacity[j] >= 0.5 and not relayed[j])
        return next(good, None)

    def actions(self, index: int) -> list[Action]:
        if index == 0:
            return []
        assert self.seen is not None
        i, kind = divmod(index - 1, len(KINDS))
        table, name = self.seen.base_stations, self.ids[i]
        why = "chosen by the learned policy"
        if KINDS[kind] in ("sleep", "wake"):
            return [Action("sleep" if kind == 0 else "wake", name, None, why)]
        if kind in (2, 3, 4):
            step = max(float(table["cell_offset_db"][i]) - SHIFT_DB, -MAX_SHIFT_DB)
            return [Action("set_cell_offset", name, {2: step, 3: DRAIN_DB, 4: 0.0}[kind], why)]
        if kind in (5, 6):
            via = None
            if kind == 5:
                active = np.array(table["state"]) == "active"
                capacity = np.asarray(table["backhaul_capacity_mbps"], dtype=float) / self.backhaul
                relayed = np.array([bool(v) for v in table["backhaul_relay"]])
                j = self._relay(i, active, capacity, relayed)
                via = None if j is None else self.ids[j]
            return [Action("relay_backhaul", name, via, why)]
        power = self.maximum[i] if kind == 7 else self.nominal[i]
        return [Action("set_tx_power", name, float(power), why)]


def score(network: dict[str, list[float]] | dict[str, FloatArray], w: Weights) -> float:
    """The same objective as in the twin's utility, in points, from network-wide telemetry."""

    def mean(name: str, default: float) -> float:
        return float(np.mean(np.nan_to_num(np.asarray(network[name], dtype=float), nan=default)))

    return (
        100 * w.quality * mean("qos_satisfied_ratio", 1.0)
        + 100 * w.critical * mean("critical_availability", 1.0)
        + 100 * w.coverage * mean("availability", 1.0)
        - 100 * w.loss * mean("packet_loss_ratio", 0.0)
        - w.latency * mean("latency_mean_ms", 0.0) / 100
        - w.power * mean("power_w", 0.0)
    )
