"""What-if evaluation: every option is tried in the same set of possible futures."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from backend.controllers.base import Action, execute
from backend.simulation.base_station import BaseStations
from backend.simulation.engine import TickResult
from backend.simulation.metrics import MetricsAccumulator
from backend.simulation.telemetry import TelemetryCollector, TelemetrySample, network_table
from backend.simulation.units import FloatArray
from backend.simulation.user_equipment import Devices

from .state_manager import StateManager, TwinEngine

OVERLOAD = 0.95  # mean load above which a station has no room left
METRICS = (
    "qos_satisfied_ratio",
    "availability",
    "critical_availability",
    "throughput_mbps",
    "packet_loss_ratio",
    "latency_mean_ms",
    "power_w",
    "handovers",  # total over the horizon
    "dropped_connections",  # total over the horizon
    "peak_load",  # mean load of the busiest station
    "overloaded_stations",  # what a cascade would start from
)
TOTALS = ("handovers", "dropped_connections")


@dataclass(frozen=True)
class Option:
    name: str
    actions: tuple[Action, ...] = ()


@dataclass(frozen=True)
class Outcome:
    """`values` has one row per possible future and one column per entry of METRICS."""

    option: Option
    values: FloatArray
    station_load: FloatArray  # (future, station), mean over the horizon

    def mean(self, metric: str) -> float:
        return float(np.nanmean(self.metric(metric)))

    def metric(self, name: str) -> FloatArray:
        return np.asarray(self.values[:, METRICS.index(name)])

    def change(self, reference: Outcome, metric: str) -> FloatArray:
        """Per future, so that luck shared by both options cancels out."""
        return np.asarray(self.metric(metric) - reference.metric(metric))


def feasible(state: StateManager, option: Option) -> bool:
    """Whether the network would accept the commands right now."""
    world = state.engine.clone()
    try:
        for action in option.actions:
            execute(world, action)
    except ValueError:
        return False
    return True


class _Essentials(TelemetryCollector):
    """Collects only what `summarise` reads."""

    def _summarise(
        self, ticks: list[TickResult], bs: BaseStations, ue: Devices, rng: np.random.Generator
    ) -> TelemetrySample:
        load = np.asarray(np.mean([t.prb_utilisation for t in ticks], axis=0))
        network = network_table(ticks, bs, ue)
        return TelemetrySample(ticks[-1].time_s, network, {"resource_utilisation": load}, {}, {})


class _NoMetrics(MetricsAccumulator):
    def __init__(self) -> None:
        pass

    def add(self, tick: TickResult, devices: Devices) -> None:
        pass


def evaluate(
    state: StateManager,
    options: Sequence[Option],
    horizon_s: float,
    futures: int,
    assumed_failures: Mapping[str, float] | None = None,
) -> list[Outcome]:
    """Simulates every option from the present. The twin's own state is left untouched.

    `assumed_failures` maps stations to the number of seconds after which they fail in every
    future. Raises ValueError if an action is impossible.
    """
    steps = max(round(horizon_s / state.engine.config.time_step_s), 1)
    ids = state.engine.stations.ids
    unknown = set(assumed_failures or {}) - set(ids)
    if unknown:
        raise ValueError(f"unknown base station {', '.join(sorted(unknown))}")
    start = state.engine.time_s
    failures = {ids.index(k): start + v for k, v in (assumed_failures or {}).items()}
    present = [state.future(member) for member in range(futures)]
    outcomes = []
    for option in options:
        rows, loads = [], []
        for base in present:
            world = base.clone()  # same state and same randomness for every option
            assert isinstance(world, TwinEngine)
            world.conditions.failures = dict(failures)
            world.paths = base.paths  # the same devices take the same ways
            world.telemetry, world.metrics = _Essentials(state.engine.config), _NoMetrics()
            for action in option.actions:
                execute(world, action)
            samples = [s for _ in range(steps) if (s := world.step()) is not None]
            row, load = summarise(samples)
            rows.append(row)
            loads.append(load)
        outcomes.append(Outcome(option, np.array(rows), np.array(loads)))
    return outcomes


def summarise(samples: Sequence[TelemetrySample]) -> tuple[list[float], FloatArray]:
    """The entries of METRICS and the mean load of every station over consecutive samples."""
    load = np.mean([s.base_stations["resource_utilisation"] for s in samples], axis=0)
    special = {
        "peak_load": float(load.max()),
        "overloaded_stations": float((load > OVERLOAD).sum()),
    }
    row = []
    for metric in METRICS:
        if metric in special:
            row.append(special[metric])
            continue
        series = np.array([s.network[metric][0] for s in samples], dtype=float)
        known = series[np.isfinite(series)]
        if metric in TOTALS:
            row.append(float(known.sum()))
        else:
            row.append(float(known.mean()) if len(known) else float("nan"))
    return row, np.asarray(load)
