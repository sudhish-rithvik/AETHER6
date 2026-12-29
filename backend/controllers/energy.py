"""Saving energy: a rule-based baseline, and the checks a station must pass before it may sleep."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

import numpy as np

from backend.digital_twin.counterfactual import Option, Outcome, evaluate, feasible
from backend.digital_twin.state_manager import StateManager
from backend.simulation.config import SimulationConfig
from backend.simulation.units import FloatArray

from .base import Action, Incident, Observation

Reserve = Literal["failure", "margin", "none"]


@dataclass(frozen=True)
class EnergySettings:
    interval_s: float = 30.0  # between two attempts to save more
    max_interval_s: float = 120.0  # reached in steps while there is nothing to save
    min_utility: float = 0.05  # points; 1 W is worth 0.01
    candidates: int = 3  # least loaded stations that are tried
    lower_power_db: float = 3.0  # step of the milder alternative to sleep
    # Hard constraints on the expected state after the change
    max_load: float = 0.7  # of any station
    max_quality_loss: float = 0.5  # points of devices meeting their target
    max_critical_loss: float = 0.0  # points of critical devices served
    max_coverage_loss: float = 0.2  # points of devices served
    # Capacity kept in reserve for a failure that may come later:
    # "failure" simulates the loss of other stations, "margin" only keeps the load below a fixed
    # level, "none" keeps nothing back
    reserve: Reserve = "failure"
    max_failure_loss: float = 3.0  # points that sleep may add to the damage of a failure
    failures_tried: int = 2
    margin_load: float = 0.5
    # Waking up again
    wake_load: float = 0.7  # expected load of a station from which a sleeping one is woken
    trend_s: float = 30.0  # look ahead with the current trend; about the wake-up time


@dataclass(frozen=True)
class Check:
    """One option of the planner and why it was or was not acceptable."""

    option: Option
    outcome: Outcome
    without: Outcome
    failure_loss: float | None  # worst extra damage if another station failed; None: not tried
    problem: str | None

    @property
    def saved_w(self) -> float:
        return -float(self.outcome.change(self.without, "power_w").mean())

    @property
    def gain(self) -> float:
        """Change of service quality in points; usually negative."""
        return 100 * float(self.outcome.change(self.without, "qos_satisfied_ratio").mean())


def plan(
    state: StateManager, horizon_s: float, futures: int, s: EnergySettings, blocked: set[str]
) -> list[Check]:
    """Tries the least loaded stations. The best acceptable option, if any, comes first."""
    bs, load = state.engine.stations, state.measured_load
    up = [int(i) for i in np.argsort(load, kind="stable") if bs.active[i]]
    helpers = {int(v) for v in bs.relay_via if v >= 0}
    options = []
    for i in up[: s.candidates]:
        if bs.ids[i] in blocked or i in helpers or bs.relay_via[i] >= 0 or len(up) < 2:
            continue
        why = f"low demand: {load[i]:.0%} busy"
        options.append(Option(f"sleep {bs.ids[i]}", (Action("sleep", bs.ids[i], None, why),)))
        power = bs.tx_power_dbm[i] - s.lower_power_db
        if power >= bs.min_tx_power_dbm[i]:
            options.append(
                Option(
                    f"less power at {bs.ids[i]}",
                    (Action("set_tx_power", bs.ids[i], float(power), why),),
                )
            )
    options = [o for o in options if feasible(state, o)]
    if not options:
        return []
    base, *outcomes = evaluate(state, [Option("no action"), *options], horizon_s, futures)
    checks = [Check(o.option, o, base, None, _problem(o, base, s)) for o in outcomes]
    checks.sort(key=lambda c: (c.problem is not None, -c.saved_w))
    if s.reserve != "failure":
        return checks
    for k, check in enumerate(checks):  # the expensive check, only until one option passes
        if check.problem or check.saved_w <= 0:
            break
        loss = _failure_loss(state, check.option, horizon_s, futures, s)
        problem = None
        if loss > s.max_failure_loss:
            problem = f"a failure elsewhere would hurt {loss:.1f} points more"
        checks[k] = replace(check, failure_loss=loss, problem=problem)
        if problem is None:
            break
    checks.sort(key=lambda c: (c.problem is not None, -c.saved_w))
    return checks


def _problem(o: Outcome, base: Outcome, s: EnergySettings) -> str | None:
    """The first hard constraint that the option breaks."""

    def lost(metric: str) -> float:
        return -100 * float(np.nan_to_num(o.change(base, metric)).mean())

    if o.mean("peak_load") > s.max_load:
        return f"the busiest station would reach {o.mean('peak_load'):.0%}"
    if s.reserve == "margin" and o.mean("peak_load") > s.margin_load:
        return f"the busiest station would exceed the margin of {s.margin_load:.0%}"
    if lost("critical_availability") > s.max_critical_loss + 1e-9:
        return "critical devices would lose service"
    if lost("availability") > s.max_coverage_loss:
        return "devices would lose coverage"
    if lost("qos_satisfied_ratio") > s.max_quality_loss:
        return f"{lost('qos_satisfied_ratio'):.1f} points fewer devices would meet their target"
    return None


def _failure_loss(
    state: StateManager, option: Option, horizon_s: float, futures: int, s: EnergySettings
) -> float:
    """How much worse the failure of another station would be with the option than without it.

    Tried for the stations that would then be busiest; their loss hits hardest.
    """
    target = option.actions[0].station
    ids, bs = state.engine.stations.ids, state.engine.stations
    order = [int(i) for i in np.argsort(-state.measured_load, kind="stable") if bs.active[i]]
    worst = 0.0
    for i in [i for i in order if ids[i] != target][: s.failures_tried]:
        without, with_it = evaluate(
            state, [Option("no action"), option], horizon_s, futures, {ids[i]: 1.0}
        )
        worst = max(worst, 100 * -float(with_it.change(without, "qos_satisfied_ratio").mean()))
    return worst


class LoadTrend:
    """Expected load a little ahead, from the straight line through the last samples."""

    def __init__(self, span: int = 30) -> None:
        self.span = span
        self._load: list[FloatArray] = []

    def add(self, load: FloatArray) -> None:
        self._load = [*self._load[-(self.span - 1) :], np.asarray(load, dtype=float)]

    def ahead(self, seconds: float) -> FloatArray:
        past = np.stack(self._load)
        if len(past) < self.span:
            return np.asarray(past.mean(axis=0))
        x = np.arange(len(past)) - (len(past) - 1) / 2
        slope = x @ past / (x @ x)
        return np.asarray(past.mean(axis=0) + np.maximum(slope, 0) * (x[-1] + seconds))


def nearest_sleeping(seen: Observation, station: int) -> int | None:
    table = seen.base_stations
    position = np.column_stack([table["x_m"], table["y_m"]])
    order = np.argsort(np.hypot(*(position - position[station]).T), kind="stable")
    return next((int(j) for j in order if table["state"][j] == "sleeping"), None)


@dataclass(frozen=True)
class RuleSettings:
    sleep_load: float = 0.2  # a station below this load may sleep
    neighbour_load: float = 0.4  # if all others are below this one
    wake_load: float = 0.7
    interval_s: float = 30.0


class EnergyRules:
    """Baseline D: sleeps and wakes stations by load alone and knows nothing about failures."""

    name = "energy"

    def __init__(self, config: SimulationConfig, settings: RuleSettings | None = None) -> None:
        self.settings = settings or RuleSettings()
        self.incidents: list[Incident] = []
        self._trend = LoadTrend(10)
        self._changed_s = 0.0

    def decide(self, observation: Observation) -> list[Action]:
        s, now, table = self.settings, observation.time_s, observation.base_stations
        self._trend.add(table["resource_utilisation"])
        load = self._trend.ahead(0)
        up = [i for i, state in enumerate(table["state"]) if state == "active"]
        if not up:
            return []
        busiest = max(up, key=lambda i: load[i])
        if load[busiest] > s.wake_load and "waking" not in table["state"]:
            j = nearest_sleeping(observation, busiest)
            if j is not None:
                name = table["base_station_id"][j]
                why = f"{table['base_station_id'][busiest]} is {load[busiest]:.0%} busy"
                return [Action("wake", name, None, why)]
        idlest = min(up, key=lambda i: load[i])
        quiet = load[idlest] < s.sleep_load and load[busiest] < s.neighbour_load
        if len(up) > 1 and quiet and now - self._changed_s >= s.interval_s:
            self._changed_s = now
            why = f"low demand: {load[idlest]:.0%} busy"
            return [Action("sleep", table["base_station_id"][idlest], None, why)]
        return []
