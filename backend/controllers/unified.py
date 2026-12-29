"""Self-healing that tries its options in the digital twin before touching the network.

Detect or expect trouble, propose options, try them in the twin, weigh benefit against risk, act,
compare the real effect with the forecast, and undo what did not work. While the twin is out of
step with the network, the fixed rules of the reactive controller take over.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from backend.digital_twin.counterfactual import Option, Outcome, evaluate, feasible
from backend.digital_twin.state_manager import StateManager
from backend.digital_twin.synchronization import DigitalTwin
from backend.simulation.config import SimulationConfig
from backend.simulation.telemetry import Table
from backend.simulation.units import FloatArray

from .base import Action, Incident, Observation
from .energy import EnergySettings, LoadTrend, nearest_sleeping, plan
from .reactive import DRAIN_DB, ReactiveController
from .risk import Assessment, Weights, assess

NO_ACTION = "no action"
RULES = "fixed rules"
SERVICE = ("qos_satisfied_ratio", "critical_availability", "availability")


def failure_probability(health: FloatArray) -> FloatArray:
    """Chance of failing within 60 s, given the health sensor's mean over 10 s.

    Observed frequencies in the training and validation runs of the prediction dataset; they
    depend on how often stations wear out there. No learned model did better on unseen runs.
    """
    return np.select([health >= 0.96, health >= 0.8, health >= 0.4], [0.006, 0.18, 0.3], 0.5)


@dataclass(frozen=True)
class UnifiedSettings:
    weights: Weights = field(default_factory=Weights)
    seed: int = 7919
    # Also the time after which the real effect is judged. The wake-up time comes on top if waking
    # a station is an option
    horizon_s: float = 20.0
    futures: int = 4
    interval_s: float = 10.0  # between decisions while something is wrong
    max_options: int = 10
    min_utility: float = 0.5  # points an intervention must promise
    restore_utility: float = -0.5  # going back to normal settings needs less
    cooldown_s: float = 20.0  # before the same setting may be changed again
    rollback_cooldown_s: float = 60.0
    proposal_s: float = 60.0  # how long a proposal waits for approval
    max_commands: int = 12  # per minute
    watch_load: float = 0.85  # a station above this load is worth a look
    expected_failure: float = 0.1  # probability from which a failure is planned for
    rollback_margin: float = 1.0  # points below what no action would have given
    predictive: bool = True  # plan for failures the health sensor points to
    cautious: bool = True  # False ignores every kind of uncertainty (baseline E)
    verify: bool = True
    energy: EnergySettings | None = None  # None: self-healing only


@dataclass(frozen=True)
class Verification:
    time_s: float
    expected: float  # predicted effect against no action, in points
    observed: float  # observed level against the predicted level without action
    verdict: str  # "confirmed", "no clear effect", "rolled back" or "inconclusive"


@dataclass
class Decision:
    id: int
    time_s: float
    trigger: str
    # "twin", "energy", "precaution", or "rules" while the twin cannot be relied on
    mode: str
    chosen: str
    explanation: str
    actions: list[Action]
    options: list[tuple[str, Assessment]] = field(default_factory=list)
    confidence: float = 0.0
    # "no action", "executed", "proposed" (waits for a person), "expired" or "rolled back"
    status: str = "no action"
    verification: Verification | None = None


@dataclass
class _Trial:
    """An action whose effect is still being observed."""

    decision: Decision | None
    due_s: float
    undo: list[Action]
    without: FloatArray  # service level per future, predicted without the action
    expected: float
    levels: list[float] = field(default_factory=list)


class UnifiedController:
    """`name` is "aether6" if it also saves energy, else "unified"."""

    name: str

    def __init__(
        self,
        config: SimulationConfig,
        settings: UnifiedSettings | None = None,
        twin: DigitalTwin | None = None,
    ) -> None:
        self.settings = settings or UnifiedSettings()
        self.name = "aether6" if self.settings.energy else "unified"
        self._trend = LoadTrend()
        self._pause_s = self.settings.energy.interval_s if self.settings.energy else 0.0
        self._next_saving_s = 60.0  # let the twin get to know the network first
        self._full_power = [float(p) for p in ReactiveController(config).nominal_power]
        self.twin = twin or DigitalTwin(StateManager(config, self.settings.seed))
        self.rules = ReactiveController(config)
        self.ids = self.rules.ids
        self.decisions: list[Decision] = []
        self._health: list[FloatArray] = []
        self.autonomous = True  # False: only recommend, and let a person decide
        self._trial: _Trial | None = None
        self._ready: _Trial | None = None  # what to observe once a proposal is approved
        self._requested = False
        self._next_s = 0.0
        self._known = 0  # incidents seen so far
        self._undo: dict[int, list[Action]] = {}
        self._blocked: dict[tuple[str, str], float] = {}
        self._commands: list[float] = []
        self._record: dict[str, list[int]] = {}  # action kind -> [worked, tried]

    @property
    def incidents(self) -> list[Incident]:
        return self.rules.incidents

    # --- one step -------------------------------------------------------------------------

    def decide(self, observation: Observation) -> list[Action]:
        now, table = observation.time_s, observation.base_stations
        self._adopt_settings(table)
        proposal = self.rules.decide(observation)
        self.twin.observe(observation)
        reading = np.asarray(table["health_reading"], dtype=float)
        self._health = [*self._health[-9:], reading]

        fresh = self.incidents[self._known :]
        self._known = len(self.incidents)
        undo = self._follow_up(now, observation, bool(fresh))
        if undo:
            self._next_s = now + self.settings.interval_s
            return undo
        chance = self._failure_chance(table)
        if fresh:
            self.rules.nominal_power = list(self._full_power)  # no more saving on power
        if self.settings.energy and (awake := self._wake_early(now, observation, chance)):
            return awake
        busy = self._trial is not None or now < self._next_s
        if not fresh and not self._requested and busy:
            return []
        waiting = self._ready.decision if self._ready else None
        patience = waiting is not None and now < waiting.time_s + self.settings.proposal_s
        if patience and not fresh and not self._requested:
            return []  # give the person time to decide
        trigger = self._trigger(fresh, chance, table, proposal)
        if trigger is None:
            return self._save_energy(now, observation)
        self._next_s = now + self.settings.interval_s
        return self._choose(now, observation, trigger, proposal, chance)

    def _adopt_settings(self, table: Table) -> None:
        """The rules compare with what the network really uses, whoever has set it."""
        index = {name: i for i, name in enumerate(self.ids)}
        self.rules.power = [float(v) for v in table["tx_power_dbm"]]
        self.rules.offset = [float(v) for v in table["cell_offset_db"]]
        self.rules.relay = [index.get(v) for v in table["backhaul_relay"]]

    def _failure_chance(self, table: Table) -> FloatArray:
        if not self.settings.predictive:
            return np.zeros(len(self.ids))
        past = np.stack(self._health)
        known = np.isfinite(past)
        total = np.where(known, past, 0).sum(axis=0)
        health = np.divide(total, known.sum(axis=0), out=np.ones(len(self.ids)),
                           where=known.any(axis=0))  # fmt: skip
        up = np.array(table["state"]) == "active"
        return np.where(up, failure_probability(health), 0.0)

    def _trigger(
        self, fresh: list[Incident], chance: FloatArray, table: Table, proposal: list[Action]
    ) -> str | None:
        if self._requested:
            self._requested = False
            return "requested by the operator"
        if fresh:
            return "; ".join(f"{i.kind.replace('_', ' ')} at {i.station}" for i in fresh)
        s, worst = self.settings, int(np.argmax(chance))
        if chance[worst] >= s.expected_failure:
            return f"{self.ids[worst]} may fail soon ({chance[worst]:.0%} within a minute)"
        open_ones = [i for i in self.incidents if i.closed_s is None]
        if open_ones:
            return f"{open_ones[-1].kind.replace('_', ' ')} at {open_ones[-1].station} goes on"
        load = table["resource_utilisation"]
        if load.max() >= s.watch_load:
            return f"{self.ids[int(np.argmax(load))]} is {load.max():.0%} busy"
        return "settings differ from normal" if proposal else None

    # --- choosing -------------------------------------------------------------------------

    def _choose(
        self,
        now: float,
        seen: Observation,
        trigger: str,
        proposal: list[Action],
        chance: FloatArray,
    ) -> list[Action]:
        s, twin = self.settings, self.twin
        if twin.error is None or (twin.degraded and s.cautious):
            actions = self._allowed(now, proposal)
            if actions:
                state = "has not been checked yet" if twin.error is None else "is out of step"
                why = f"The digital twin {state}, so the fixed rules decide."
                undo = self._inverse(seen.base_stations, actions)
                return self._settle(
                    Decision(0, now, trigger, "rules", RULES, why, actions, status="proposed"),
                    _Trial(None, np.inf, undo, np.zeros(1), 0.0),
                )
            return []

        nothing = Option(NO_ACTION)
        options = [
            o for o in self._options(seen, proposal, chance)
            if len(self._allowed(now, list(o.actions))) == len(o.actions)
            and feasible(twin.state, o)
        ][: s.max_options]  # fmt: skip
        if not options:
            return []
        worst = int(np.argmax(chance))
        p = float(chance[worst]) if chance[worst] >= s.expected_failure else 0.0
        failing = {self.ids[worst]: 5.0}
        # A station that is woken up helps only once it is awake, so look further ahead
        waking = [self.ids.index(a.station) for o in options for a in o.actions if a.kind == "wake"]
        delay = twin.state.engine.stations.wake_delay_s
        horizon = s.horizon_s + max((float(delay[i]) for i in waking), default=0.0)

        def run(tried: list[Option]) -> list[list[Outcome]]:
            calm = evaluate(twin.state, tried, horizon, s.futures)
            bad = evaluate(twin.state, tried, horizon, s.futures, failing) if p else calm
            return [[a, b] for a, b in zip(calm, bad, strict=True)]

        def judge(option: Option, pair: list[Outcome]) -> Assessment:
            branches = [(1 - p, pair[0], base[0]), (p, pair[1], base[1])]
            return self._assess([b for b in branches if b[0] > 0], option)

        base, *tried = run([nothing, *options])
        results = [(o, judge(o, r), r) for o, r in zip(options, tried, strict=True)]
        merged = self._merge(now, results)
        if merged is not None:
            [outcome] = run([merged])
            results.append((merged, judge(merged, outcome), outcome))
        results.sort(key=lambda r: -r[1].utility)

        allowed = [r for r in results if r[1].violation is None]
        best = next((r for r in allowed if r[1].utility >= self._threshold(r[0])), None)
        decision = Decision(
            0, now, trigger, "twin", NO_ACTION, "", [],
            [(o.name, a) for o, a, _ in results], twin.confidence,
        )  # fmt: skip
        if best is None:
            decision.explanation = self._why_not(results[0][0], results[0][1])
            self._add(decision)
            return []
        option, verdict, outcome = best
        decision.chosen, decision.actions = option.name, list(option.actions)
        decision.explanation = self._why(option, verdict, results)
        decision.status = "proposed"
        without = self._level(base[0])
        return self._settle(decision, _Trial(
            None, now + horizon, self._inverse(seen.base_stations, decision.actions),
            without, float((self._level(outcome[0]) - without).mean()),
        ))  # fmt: skip

    def _settle(self, decision: Decision, trial: _Trial) -> list[Action]:
        """Carries the decision out, or leaves it to a person."""
        self._add(decision)
        trial.decision = decision
        self._ready = trial
        return self.approve(decision.id) if self.autonomous else []

    # --- a person in the loop ---------------------------------------------------------------

    def consider(self) -> None:
        """Take a decision with the next sample, whatever the state of the network."""
        self._requested = True

    def save_now(self) -> None:
        """Look for savings with the next sample, unless something more urgent is going on."""
        if self.settings.energy is None:
            raise ValueError("this controller does not save energy")
        self._next_saving_s = self._next_s = 0.0

    def approve(self, number: int) -> list[Action]:
        """The commands of a proposal, which from now on counts as executed."""
        trial = self._ready
        if trial is None or trial.decision is None or trial.decision.id != number:
            raise ValueError(f"decision {number} is not waiting for approval")
        decision, self._ready = trial.decision, None
        now = self.twin.state.time_s or 0.0
        trial.due_s += now - decision.time_s
        decision.status = "executed"
        self._note(now, decision.actions)
        self._undo[decision.id] = trial.undo
        for a in decision.actions:
            i = self.ids.index(a.station)
            if decision.mode == "energy" and a.kind == "set_tx_power":
                self.rules.nominal_power[i] = float(a.value or 0)  # the new normal
            if a.kind == "wake":
                self._blocked[a.station, "sleep"] = now + self.settings.rollback_cooldown_s * 2
        self._trial = trial if self.settings.verify and np.isfinite(trial.due_s) else None
        return decision.actions

    def revert(self, number: int) -> list[Action]:
        """The commands that restore the settings from before the newest executed decision."""
        done = [d for d in self.decisions if d.status == "executed"]
        if not done or done[-1].id != number:
            raise ValueError("only the newest executed decision can be undone")
        done[-1].status = "rolled back"
        self.rules.nominal_power = list(self._full_power)
        self._trial = None
        undo = self._undo[number]
        self._note(self.twin.state.time_s or 0.0, undo, self.settings.rollback_cooldown_s)
        return undo

    def _options(
        self, seen: Observation, proposal: list[Action], chance: FloatArray
    ) -> list[Option]:
        """What might help, most urgent station first. The fixed rules are always among them."""
        table, s = seen.base_stations, self.settings
        state, load = np.array(table["state"]), table["resource_utilisation"]
        position = np.column_stack([table["x_m"], table["y_m"]])
        rules, find = self.rules, self.rules.detector.find
        found: dict[frozenset[tuple[str, str, object]], Option] = {}

        def offer(name: str, *actions: Action) -> None:
            key = frozenset((a.kind, a.station, a.value) for a in actions)
            if actions and key not in found:
                found[key] = Option(name, actions)

        offer(RULES, *proposal)
        for station in dict.fromkeys(a.station for a in proposal):
            offer(f"{RULES} at {station}", *[a for a in proposal if a.station == station])

        def urgency(i: int) -> tuple[bool, float]:
            return state[i] == "failed", float(max(load[i], 2 * chance[i]))

        for i in sorted(range(len(self.ids)), key=urgency, reverse=True):
            name = self.ids[i]
            near = np.argsort(np.hypot(*(position - position[i]).T), kind="stable")[1:]
            up = [int(j) for j in near if state[j] == "active"]
            asleep = [int(j) for j in near[:6] if state[j] == "sleeping"]
            cut, outage = find("backhaul_fault", name), find("outage", name)
            jam = find("congestion", name)
            number = next((x.id for x in (outage, cut, jam) if x), None)
            hot = state[i] == "active" and load[i] >= s.watch_load
            at_risk = chance[i] >= s.expected_failure
            if (outage or hot or at_risk) and asleep:
                why = f"add capacity near {name}"
                offer(f"wake {self.ids[asleep[0]]}",
                      Action("wake", self.ids[asleep[0]], None, why, number))  # fmt: skip
            if cut and rules.can_relay[i]:
                for j in up[:3]:
                    why = f"carry the traffic of {name} over {self.ids[j]}"
                    offer(f"relay {name} over {self.ids[j]}",
                          Action("relay_backhaul", name, self.ids[j], why, number))  # fmt: skip
            if cut or at_risk:
                why = "move devices away before the station fails" if at_risk else "bypass the link"
                for db in (DRAIN_DB, -8.0):
                    offer(f"{db:g} dB handover bias at {name}",
                          Action("set_cell_offset", name, db, why, number))  # fmt: skip
            if hot:
                now_db = float(table["cell_offset_db"][i])
                for step in (3.0, 6.0):
                    db = max(now_db - step, DRAIN_DB)
                    offer(f"{db:g} dB handover bias at {name}",
                          Action("set_cell_offset", name, db, "shift devices to other cells",
                                 number))  # fmt: skip
            if outage:
                why = f"cover the area of {name}"
                boost = [
                    Action("set_tx_power", self.ids[j], rules.max_power[j], why, number)
                    for j in up[:3] if table["tx_power_dbm"][j] < rules.max_power[j]
                ]  # fmt: skip
                offer(f"more power around {name}", *boost)
                offer(f"more power next to {name}", *boost[:1])
        return list(found.values())

    def _merge(
        self, now: float, results: list[tuple[Option, Assessment, list[Outcome]]]
    ) -> Option | None:
        """The best useful option of every station taken together."""
        parts: list[Action] = []
        taken: set[str] = set()
        names = []
        for option, verdict, _ in sorted(results, key=lambda r: -r[1].utility):
            stations = {a.station for a in option.actions}
            useful = verdict.violation is None and verdict.utility >= self._threshold(option)
            if useful and not stations & taken:
                parts += option.actions
                taken |= stations
                names.append(option.name)
        if len(names) < 2 or len(self._allowed(now, parts)) < len(parts):
            return None
        merged = Option(" + ".join(names), tuple(parts))
        return merged if feasible(self.twin.state, merged) else None

    def _assess(self, branches: list[tuple[float, Outcome, Outcome]], option: Option) -> Assessment:
        s, twin = self.settings, self.twin
        error = (twin.error or 0.0) / twin.settings.max_error
        weights = s.weights
        if not s.cautious:
            error = 0.0
            weights = _bold(weights)
        trust = min((self.trust(a.kind) for a in option.actions), default=1.0)
        return assess(
            branches, weights, len(twin.state.engine.devices), len(option.actions), error,
            trust if s.cautious else 1.0,
        )  # fmt: skip

    def trust(self, kind: str) -> float:
        """Share of such actions that kept their promise, starting from a benevolent prior."""
        worked, tried = self._record.get(kind, [0, 0])
        return (worked + 4) / (tried + 4)

    # --- saving energy ----------------------------------------------------------------------

    def _wake_early(self, now: float, seen: Observation, chance: FloatArray) -> list[Action]:
        """Capacity takes a while to come back, so it is recalled on the first sign of need."""
        s, table = self.settings.energy, seen.base_stations
        assert s is not None
        self._trend.add(table["resource_utilisation"])
        states = list(table["state"])
        if "sleeping" not in states or "waking" in states or self._ready is not None:
            return []
        expected = self._trend.ahead(s.trend_s)
        i = int(np.argmax(expected))
        outage = next(
            (x for x in self.incidents if x.kind == "outage" and x.closed_s is None), None
        )
        if outage:
            i, trigger = self.ids.index(outage.station), f"outage at {outage.station}"
        elif chance.max() >= self.settings.expected_failure:
            i = int(np.argmax(chance))
            trigger = f"{self.ids[i]} may fail soon ({chance[i]:.0%} within a minute)"
        elif expected[i] >= s.wake_load:
            trigger = f"{self.ids[i]} is heading for {min(expected[i], 1):.0%} load"
        else:
            return []
        j = nearest_sleeping(seen, i)
        if j is None:
            return []
        self.rules.nominal_power = list(self._full_power)
        action = Action("wake", self.ids[j], None, trigger, outage.id if outage else None)
        if not self._allowed(now, [action]):
            return []
        self._drop_trial(now)
        why = "Precaution: waking takes time, so the reserve is called back before it is needed."
        return self._settle(
            Decision(0, now, trigger, "precaution", f"wake {self.ids[j]}", why, [action],
                     confidence=self.twin.confidence, status="proposed"),
            _Trial(None, np.inf, [Action("sleep", self.ids[j], None, "undo")], np.zeros(1), 0.0),
        )  # fmt: skip

    def _save_energy(self, now: float, seen: Observation) -> list[Action]:
        """In quiet times: sleep or lower the power of a station, if the twin sees no harm."""
        s, twin, cfg = self.settings.energy, self.twin, self.settings
        if s is None or now < self._next_saving_s or twin.error is None or twin.degraded:
            return []
        if (
            self._trend.ahead(s.trend_s).max() >= s.max_load
            or "waking" in seen.base_stations["state"]
        ):
            return []
        self._next_saving_s = now + self._pause_s
        blocked = {
            name for (name, kind), until in self._blocked.items()
            if until > now and kind in ("sleep", "wake", "set_tx_power")
        }  # fmt: skip
        checks = plan(twin.state, cfg.horizon_s, cfg.futures, s, blocked)
        if not checks:
            return []
        w, options = cfg.weights, []
        for c in checks:
            risk = {"later_failure": w.later_failure * (c.failure_loss or 0.0)}
            options.append((c.option.name, Assessment(
                -max(-c.gain, 0.0), w.power * c.saved_w, w.command, risk["later_failure"], risk,
                c.problem,
            )))  # fmt: skip
        best, verdict = checks[0], options[0][1]
        decision = Decision(
            0, now, "low demand", "energy", NO_ACTION, "", [], options, twin.confidence
        )
        if best.problem or verdict.utility < s.min_utility:
            decision.explanation = (
                f"Nothing can be saved safely: {best.problem}." if best.problem
                else "Nothing left that is worth saving."
            )  # fmt: skip
            self._pause_s = min(2 * self._pause_s, s.max_interval_s)
            self._add(decision)
            return []
        self._pause_s = s.interval_s
        decision.chosen, decision.actions = best.option.name, list(best.option.actions)
        decision.explanation = f"Saves {best.saved_w:.0f} W without breaking a constraint."
        if best.failure_loss is not None:
            decision.explanation += (
                f" If another station failed, quality would drop by {best.failure_loss:.1f} points"
                " more than now."
            )
        decision.status = "proposed"
        without = self._level(best.without)
        return self._settle(decision, _Trial(
            None, now + cfg.horizon_s, self._inverse(seen.base_stations, decision.actions),
            without, float((self._level(best.outcome) - without).mean()),
        ))  # fmt: skip

    def _drop_trial(self, now: float) -> None:
        """Something else has been changed, so the effect can no longer be told apart."""
        trial, self._trial = self._trial, None
        if trial and trial.decision and trial.levels:
            effect = float(np.mean(trial.levels)) - float(trial.without.mean())
            trial.decision.verification = Verification(now, trial.expected, effect, "inconclusive")

    def _threshold(self, option: Option) -> float:
        rules = self.rules
        for a in option.actions:
            i = self.ids.index(a.station)
            normal = {"set_tx_power": rules.nominal_power[i], "set_cell_offset": 0.0,
                      "relay_backhaul": None}  # fmt: skip
            if a.kind not in normal or a.value != normal[a.kind]:
                return self.settings.min_utility
        return self.settings.restore_utility

    # --- limits ---------------------------------------------------------------------------

    def _allowed(self, now: float, actions: list[Action]) -> list[Action]:
        recent = sum(t > now - 60 for t in self._commands)
        free = [a for a in actions if self._blocked.get((a.station, a.kind), -1.0) <= now]
        return free[: max(self.settings.max_commands - recent, 0)]

    def _note(self, now: float, actions: list[Action], cooldown: float | None = None) -> None:
        self._commands = [t for t in self._commands if t > now - 60] + [now] * len(actions)
        for a in actions:
            self._blocked[a.station, a.kind] = now + (cooldown or self.settings.cooldown_s)

    # --- after acting ---------------------------------------------------------------------

    @staticmethod
    def _level(outcome: Outcome) -> FloatArray:
        """Service level per future in points: mean of quality, critical service and coverage."""
        return np.asarray(100 * np.mean([outcome.metric(m) for m in SERVICE], axis=0))

    def _follow_up(self, now: float, seen: Observation, disturbed: bool) -> list[Action]:
        """Compares the real effect of the last action with the forecast; may undo it."""
        trial = self._trial
        if trial is None or trial.decision is None:
            return []
        level = 100 * float(np.nanmean([seen.network[m][0] for m in SERVICE]))
        trial.levels.append(level)
        if now + 1e-9 < trial.due_s and not disturbed:
            return []
        self._trial = None
        reference = float(trial.without.mean())
        effect = float(np.mean(trial.levels)) - reference
        undo: list[Action] = []
        if disturbed:
            verdict = "inconclusive"
        else:
            margin = self.settings.rollback_margin
            spread = max(reference - float(trial.without.min()), 0.0)
            worked = effect >= trial.expected / 2 if trial.expected > 0 else effect >= -margin
            for kind in {a.kind for a in trial.decision.actions}:
                record = self._record.setdefault(kind, [0, 0])
                record[0] += worked
                record[1] += 1
            verdict = "confirmed" if worked else "no clear effect"
            if effect < -(margin + spread):
                verdict = "rolled back"
                undo = self.revert(trial.decision.id)
        trial.decision.verification = Verification(now, trial.expected, effect, verdict)
        return undo

    def _inverse(self, table: Table, actions: list[Action]) -> list[Action]:
        why = "undo: the network did worse than expected without any action"
        undo = []
        for a in reversed(actions):
            i = self.ids.index(a.station)
            if a.kind == "wake":
                undo.append(Action("sleep", a.station, None, why, a.incident))
                continue
            if a.kind == "sleep":
                undo.append(Action("wake", a.station, None, why, a.incident))
                continue
            before = {
                "set_tx_power": table["tx_power_dbm"][i],
                "set_cell_offset": table["cell_offset_db"][i],
                "relay_backhaul": table["backhaul_relay"][i] or None,
            }[a.kind]
            value = before if before is None or isinstance(before, str) else float(before)
            undo.append(Action(a.kind, a.station, value, why, a.incident))
        return undo

    # --- explaining -----------------------------------------------------------------------

    def _add(self, decision: Decision) -> None:
        decision.id = len(self.decisions) + 1
        for old in self.decisions[-1:]:
            if old.status == "proposed":
                old.status = "expired"
        self._ready = None
        self.decisions.append(decision)

    def _why(
        self, option: Option, a: Assessment, results: list[tuple[Option, Assessment, list[Outcome]]]
    ) -> str:
        others = [r for r in results if r[0] is not option]
        text = (
            f"Expected gain over no action {_tidy(a.benefit)} points, energy {_tidy(a.energy)}, "
            f"cost {a.cost:.1f}, risk {a.risk:.1f}."
        )
        if others:
            text += f" Next best: {others[0][0].name} ({others[0][1].utility:+.1f} in total)."
        banned = [r for r in others if r[1].violation]
        if banned:
            text += f" Ruled out: {banned[0][0].name}, because {banned[0][1].violation}."
        return text

    def _why_not(self, option: Option, a: Assessment) -> str:
        if a.violation:
            return f"The best option, {option.name}, is ruled out: {a.violation}."
        need = self._threshold(option)
        return (
            f"The best option, {option.name}, promises {a.utility:+.1f} points in total; "
            f"{need:+.1f} are needed."
        )


def _tidy(value: float) -> str:
    return f"{round(value, 1) + 0.0:+.1f}"  # the addition turns -0.0 into 0.0


def _bold(w: Weights) -> Weights:
    return replace(w, uncertainty=0.0, twin_error=0.0, disruption=0.0)
