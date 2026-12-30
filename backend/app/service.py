"""Runs one simulation in a background thread and exposes thread-safe views of it."""

from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import asdict
from typing import Any, Literal

import numpy as np

from backend.controllers.base import ControlLoop, make_controller, observation
from backend.controllers.energy import EnergySettings, plan
from backend.controllers.unified import Decision, UnifiedController, UnifiedSettings
from backend.digital_twin.cascade import LIMIT, dependencies
from backend.digital_twin.counterfactual import METRICS, Option, Outcome, evaluate
from backend.digital_twin.state_manager import StateManager
from backend.digital_twin.synchronization import DigitalTwin, TwinSettings
from backend.intelligence.registry import Prediction, Predictor
from backend.intelligence.training import LOAD_HORIZONS_S
from backend.simulation.config import AnyEvent, SimulationConfig
from backend.simulation.engine import SimulationEngine
from backend.simulation.telemetry import Table, TelemetrySample

from .database import (
    ActionRow,
    AnomalyRow,
    BaseStationRow,
    Database,
    DecisionRow,
    DeviceRow,
    EventRow,
    IncidentRow,
    PredictionRow,
    RunRow,
    TelemetryRow,
    TwinEvaluationRow,
)

Status = Literal["idle", "ready", "running", "paused", "stopped", "finished", "error"]
HISTORY = 3600
BATCH = 30
STORE_PREDICTIONS_EVERY_S = 10.0  # simulated time
FORECAST_EVERY_S = 1.0  # real time between two forecasts of the live twin


class Conflict(Exception):
    """The request does not fit the current state of the simulation."""


def clean(value: Any) -> Any:
    """Convert NumPy values to JSON types; NaN becomes null."""
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        return round(value, 6) if np.isfinite(value) else None
    return value


def records(table: Table) -> list[dict[str, Any]]:
    columns = {k: clean(v) for k, v in table.items()}
    return [dict(zip(columns, row, strict=True)) for row in zip(*columns.values(), strict=True)]


class SimulationService:
    def __init__(
        self,
        database: Database,
        kept_runs: int,
        max_links: int,
        predictor: Predictor | None = None,
    ) -> None:
        self.predictor = predictor
        self.twin: DigitalTwin | None = None
        self.planner: UnifiedController | None = None
        self.autonomous = True
        self._evaluating = threading.Lock()
        self._forecast_at = 0.0  # real time of the last forecast
        self._predicting = threading.Lock()
        self._predicted: tuple[tuple[str, float], dict[str, Any]] | None = None
        self._stored: tuple[str, float] = ("", 0.0)  # the last predictions in the database
        self.database = database
        self.kept_runs = kept_runs
        self.max_links = max_links
        self.lock = threading.RLock()
        self.wake = threading.Condition(self.lock)
        self.loop: ControlLoop | None = None
        self.controller = "none"
        self.config: SimulationConfig | None = None
        self.run_id = ""
        self.status: Status = "idle"
        self.error: str | None = None
        self.speed = 1.0  # simulated seconds per second; 0 = as fast as possible
        self.latest: TelemetrySample | None = None
        self.samples = 0
        self.history: deque[tuple[int, dict[str, Any]]] = deque(maxlen=HISTORY)
        self.manual_actions = 0
        self._pending: list[TelemetrySample] = []
        self._saved_events = self._saved_actions = 0
        self._thread: threading.Thread | None = None

    @property
    def engine(self) -> SimulationEngine | None:
        return self.loop.engine if self.loop else None

    # --- digital twin -----------------------------------------------------------------------

    def twin_state(self) -> dict[str, Any] | None:
        with self.lock:
            return dict(clean(self.twin.describe())) if self.twin else None

    def dependencies(self) -> dict[str, Any] | None:
        """What a failure of each station would do to the others, as a quick estimate."""
        with self.lock:
            if self.twin is None or self.twin.state.time_s is None:
                return None
            state = self.twin.state.copy()
        graph = dependencies(state)
        return dict(
            clean(
                {
                    "data_kind": "predicted",
                    "time_s": state.time_s,
                    "overload_limit": LIMIT,
                    "base_station_ids": graph.ids,
                    "load": graph.load,
                    "spill": graph.spill,
                    "chains": [asdict(c) for c in graph.chains],
                }
            )
        )

    def evaluate(
        self,
        options: list[Option],
        horizon_s: float,
        futures: int,
        assumed_failures: dict[str, float],
    ) -> dict[str, Any]:
        """Tries options in the twin. The running simulation is neither changed nor held up."""
        with self.lock:
            if self.twin is None or self.twin.state.time_s is None:
                raise Conflict("the twin has not seen any telemetry yet")
            run_id, time_s, confidence = self.run_id, self.twin.state.time_s, self.twin.confidence
            degraded = self.twin.degraded
            state = self.twin.state.copy()
        with self._evaluating:  # one at a time: each takes a processor core for seconds
            everything = [Option("No action"), *options]
            outcomes = evaluate(state, everything, horizon_s, futures, assumed_failures)
        ids = state.engine.stations.ids
        result = dict(
            clean(
                {
                    "data_kind": "predicted",
                    "run_id": run_id,
                    "time_s": time_s,
                    "horizon_s": horizon_s,
                    "futures": futures,
                    "confidence": confidence,
                    "degraded": degraded,
                    "assumed_failures": assumed_failures,
                    "base_station_ids": ids,
                    "options": [_outcome_view(o, outcomes[0]) for o in outcomes],
                }
            )
        )
        with self.database.session.begin() as session:
            if session.get(RunRow, run_id) is not None:  # the run may have been deleted meanwhile
                row = TwinEvaluationRow(run_id=run_id, time_s=time_s, result=result)
                session.add(row)
                session.flush()
                result = {"id": row.id, **result}
        return result

    # --- decisions ----------------------------------------------------------------------------

    def healing_state(self) -> dict[str, Any]:
        with self.lock:
            decisions = self.planner.decisions if self.planner else []
            return {
                "autonomous": self.autonomous,
                "decisions": [clean(decision_view(d)) for d in decisions],
            }

    def savings(self) -> dict[str, Any] | None:
        """What could be switched down right now, tried in the twin. Changes nothing."""
        with self.lock:
            if self.twin is None or self.twin.error is None:
                return None
            state, degraded = self.twin.state.copy(), self.twin.degraded
        defaults, settings = UnifiedSettings(), EnergySettings()
        with self._evaluating:
            checks = plan(state, defaults.horizon_s, defaults.futures, settings, set())
        return dict(
            clean(
                {
                    "data_kind": "predicted",
                    "time_s": state.time_s,
                    "degraded": degraded,
                    "constraints": asdict(settings),
                    "options": [
                        {
                            "name": c.option.name,
                            "actions": [asdict(a) for a in c.option.actions],
                            "saved_w": c.saved_w,
                            "quality_change": c.gain,
                            "peak_load": c.outcome.mean("peak_load"),
                            "failure_loss": c.failure_loss,
                            "problem": c.problem,
                        }
                        for c in checks
                    ],
                }
            )
        )

    def save_energy(self) -> None:
        with self.lock:
            self._active_planner().save_now()

    def set_autonomous(self, autonomous: bool) -> None:
        with self.lock:
            self.autonomous = autonomous
            if self.planner:
                self.planner.autonomous = autonomous

    def plan(self) -> None:
        with self.lock:
            self._active_planner().consider()

    def approve(self, number: int) -> None:
        with self.lock:
            planner = self._active_planner()
            assert self.loop is not None
            self.loop.perform(planner.approve(number))

    def revert(self, number: int) -> None:
        with self.lock:
            planner = self._active_planner()
            assert self.loop is not None
            self.loop.perform(planner.revert(number))

    def _active_planner(self) -> UnifiedController:
        if self.planner is None:
            raise Conflict("the unified controller is not running")
        if self.status not in ("running", "paused"):
            raise Conflict(f"the simulation is {self.status}")
        return self.planner

    # --- lifecycle ------------------------------------------------------------------------

    def create(self, config: SimulationConfig, controller: str = "none") -> None:
        devices = sum(c.count for c in config.devices.classes.values())
        if devices * len(config.base_station_ids) > self.max_links:
            raise ValueError(f"devices x base stations must not exceed {self.max_links}")
        # Either may refuse its input; keep the old run in that case
        loop = ControlLoop(SimulationEngine(config), make_controller(controller, config))
        planner = loop.controller if isinstance(loop.controller, UnifiedController) else None
        if planner:
            planner.autonomous = self.autonomous
            twin = planner.twin  # which it keeps up to date itself
        else:
            twin = DigitalTwin(StateManager(config, TwinSettings().seed))
        self._halt("stopped")
        with self.lock:
            self.twin, self.planner = twin, planner
            self.loop, self.config, self.controller = loop, config, controller
            self.run_id = uuid.uuid4().hex[:12]
            self.status, self.error = "ready", None
            self.latest, self.samples, self.manual_actions = None, 0, 0
            self.history.clear()
            if self.predictor:
                self.predictor.reset()
            self._pending, self._saved_events, self._saved_actions = [], 0, 0
            self._save_run()
        self.database.prune_runs(self.kept_runs)

    def start(self) -> None:
        with self.lock:
            if self.status == "paused":
                self.resume()
                return
            if self.status != "ready":
                raise Conflict(f"cannot start a simulation that is {self.status}")
            self.status = "running"
            self._thread = threading.Thread(target=self._loop, name="simulation", daemon=True)
            self._thread.start()

    def pause(self) -> None:
        self._switch("running", "paused")

    def resume(self) -> None:
        self._switch("paused", "running")

    def stop(self) -> None:
        if self.status not in ("running", "paused", "ready"):
            raise Conflict(f"cannot stop a simulation that is {self.status}")
        self._halt("stopped")

    def reset(self) -> None:
        if self.config is None:
            raise Conflict("no simulation has been created")
        self.create(self.config, self.controller)

    def set_speed(self, speed: float) -> None:
        with self.wake:
            self.speed = speed
            self.wake.notify_all()

    def shutdown(self) -> None:
        self._halt("stopped")

    def _switch(self, expected: Status, new: Status) -> None:
        with self.wake:
            if self.status != expected:
                raise Conflict(f"simulation is {self.status}, not {expected}")
            self.status = new
            self.wake.notify_all()

    def _halt(self, status: Status) -> None:
        with self.wake:
            thread = self._thread
            if self.status in ("running", "paused", "ready"):
                self.status = status
                self._persist(final=True)
            self.wake.notify_all()
        if thread is not None and thread is not threading.current_thread():
            thread.join()
        self._thread = None

    # --- acting on the network ------------------------------------------------------------

    def act(self, action: Callable[[SimulationEngine], None]) -> None:
        with self.lock:
            if self.engine is None or self.status not in ("ready", "running", "paused"):
                raise Conflict("there is no simulation to act on")
            action(self.engine)
            self.manual_actions += 1

    def inject(self, event: AnyEvent) -> None:
        """Start an event now, whatever its time field says."""

        def apply(engine: SimulationEngine) -> None:
            engine.inject(event.model_copy(update={"time_s": engine.time_s}))

        self.act(apply)

    # --- views ----------------------------------------------------------------------------

    def describe(self) -> dict[str, Any]:
        with self.lock:
            return {
                "run_id": self.run_id,
                "status": self.status,
                "error": self.error,
                "name": self.config.name if self.config else None,
                "seed": self.config.seed if self.config else None,
                "time_s": self.engine.time_s if self.engine else 0.0,
                "duration_s": self.config.duration_s if self.config else 0.0,
                "speed": self.speed,
                "controller": self.controller,
                "manual_actions": self.manual_actions,
                "data_kind": "simulated",
            }

    def frame(self) -> dict[str, Any]:
        with self.lock:
            sample = self.latest
            state = self.describe()
        if sample is None:
            return {"simulation": state, "base_stations": [], "devices": None}
        return {
            "simulation": state,
            "base_stations": records(sample.base_stations),
            "devices": clean(sample.devices),
        }

    def metrics_since(self, sequence: int) -> tuple[int, list[dict[str, Any]]]:
        with self.lock:
            rows = [row for number, row in self.history if number > sequence]
            return self.samples, rows

    def events_since(self, index: int) -> list[dict[str, Any]]:
        with self.lock:
            return [asdict(e) for e in self.engine.log[index:]] if self.engine else []

    def incidents(self) -> list[dict[str, Any]]:
        with self.lock:
            return [asdict(i) for i in self.loop.incidents] if self.loop else []

    def actions_since(self, index: int) -> list[dict[str, Any]]:
        with self.lock:
            return [asdict(a) for a in self.loop.actions[index:]] if self.loop else []

    def predictions(self) -> dict[str, Any] | None:
        """Computed on request, so that nobody pays for predictions that nobody looks at.

        The models take tens of milliseconds, so they run outside the lock of the simulation.
        """
        with self.lock:
            window = self.predictor.window() if self.predictor else None
            if self.predictor is None or self.latest is None or window is None:
                return None
            run_id, table = self.run_id, self.latest.base_stations
        with self._predicting:  # several viewers share one calculation
            key = (run_id, float(table["timestamp_s"][0]))
            if self._predicted is None or self._predicted[0] != key:
                result = self.predictor.predict_from(window, table)
                self._predicted = key, self._prediction_view(self.predictor, result, table)
                last_run, last_s = self._stored
                if run_id != last_run or key[1] - last_s >= STORE_PREDICTIONS_EVERY_S:
                    self._stored = key
                    self._store_predictions(run_id, self._predicted[1])
            return self._predicted[1]

    def _store_predictions(self, run_id: str, view: dict[str, Any]) -> None:
        with self.database.session.begin() as session:
            if session.get(RunRow, run_id) is None:  # deleted meanwhile
                return
            session.add(PredictionRow(run_id=run_id, time_s=view["time_s"], result=view))
            session.add_all(
                AnomalyRow(run_id=run_id, time_s=view["time_s"], station=s["base_station_id"],
                           score=s["anomaly"])
                for s in view["stations"]
                if s["anomaly"] is not None and s["anomaly"] > 1
            )  # fmt: skip

    @staticmethod
    def _prediction_view(predictor: Predictor, result: Prediction, table: Table) -> dict[str, Any]:
        stations = [
            {
                "base_station_id": name,
                "failure_probability": result.failure_probability[i],
                "load": result.load[i],
                "load_upper": result.load_upper[i],
                "anomaly": result.anomaly[i],
            }
            for i, name in enumerate(table["base_station_id"])
        ]
        view = {
            "data_kind": "predicted",
            "time_s": result.time_s,
            "failure_horizon_s": predictor.settings["failure_horizon_s"],
            "failure_threshold": predictor.threshold,
            "load_horizons_s": LOAD_HORIZONS_S,
            "stations": stations,
        }
        return dict(clean(view))

    def require_engine(self) -> SimulationEngine:
        if self.engine is None:
            raise Conflict("no simulation has been created")
        return self.engine

    def summary(self) -> dict[str, Any] | None:
        with self.lock:
            if self.engine is None or not self.engine.metrics.observed_s:
                return None
            return dict(clean(self.engine.metrics.summary()))

    # --- background thread ----------------------------------------------------------------

    def _loop(self) -> None:
        try:
            self._advance()
        except Exception as error:
            with self.lock:
                self.status, self.error = "error", f"{type(error).__name__}: {error}"
                raise

    def _follow(self, twin: DigitalTwin, sample: TelemetrySample) -> None:
        """At high speed the twin checks itself less often, so that it does not become the brake."""
        made, now = twin.forecasts, time.perf_counter()
        twin.observe(observation(sample), forecast=now - self._forecast_at >= FORECAST_EVERY_S)
        if twin.forecasts > made:
            self._forecast_at = now

    def _advance(self) -> None:
        assert self.loop is not None
        loop, engine = self.loop, self.loop.engine
        dt = engine.config.time_step_s
        due = time.perf_counter()
        while True:
            with self.wake:
                if self.status == "paused":
                    self.wake.wait()
                    due = time.perf_counter()
                    continue
                if self.status != "running":
                    return
                delay = due - time.perf_counter() if self.speed else 0.0
                if delay > 0:
                    self.wake.wait(delay)  # wakes early when the speed or state changes
                    due = min(due, time.perf_counter() + (dt / self.speed if self.speed else 0))
                    continue
                sample = loop.step()
                if sample is not None:
                    self.samples += 1
                    self.latest = sample
                    if self.predictor:
                        self.predictor.observe(sample.base_stations)
                    if self.twin and not self.planner:
                        self._follow(self.twin, sample)
                    row = {k: v[0] for k, v in sample.network.items()}
                    self.history.append((self.samples, clean(row)))
                    self._pending.append(sample)
                if engine.finished:
                    self.status = "finished"
                    self._persist(final=True)
                    return
                if len(self._pending) >= BATCH:
                    self._persist()
                # Never try to catch up more than a quarter of a second of lost time
                step = dt / self.speed if self.speed else 0.0
                due = max(due + step, time.perf_counter() - 0.25)
            time.sleep(0)  # let requests take the lock

    # --- persistence ----------------------------------------------------------------------

    def _save_run(self) -> None:
        assert self.engine is not None and self.config is not None
        bs, ue = self.engine.stations, self.engine.devices
        with self.database.session.begin() as session:
            session.add(
                RunRow(
                    id=self.run_id,
                    name=self.config.name,
                    seed=self.config.seed,
                    controller=self.controller,
                    status=self.status,
                    config=self.config.model_dump(mode="json"),
                    config_sha256=self.config.digest(),
                )
            )
            session.flush()
            session.add_all(
                BaseStationRow(
                    run_id=self.run_id,
                    base_station_id=name,
                    cell_type="small" if small else "macro",
                    x_m=float(x),
                    y_m=float(y),
                )
                for name, small, (x, y) in zip(bs.ids, bs.is_small, bs.position, strict=True)
            )
            session.add_all(
                DeviceRow(run_id=self.run_id, device_id=name, device_type=ue.class_names[k])
                for name, k in zip(ue.ids, ue.class_index, strict=True)
            )

    def _persist(self, final: bool = False) -> None:
        assert self.engine is not None and self.loop is not None
        rows = [
            {
                "run_id": self.run_id,
                "time_s": sample.time_s,
                "source": row.get("base_station_id", "network"),
                "metrics": row,
            }
            for sample in self._pending
            for row in records(sample.network) + records(sample.base_stations)
        ]
        events = [
            {"run_id": self.run_id, **asdict(entry)}
            for entry in self.engine.log[self._saved_events :]
        ]
        with self.database.session.begin() as session:
            if rows:
                session.execute(TelemetryRow.__table__.insert(), rows)  # type: ignore[attr-defined]
            if events:
                session.execute(EventRow.__table__.insert(), events)  # type: ignore[attr-defined]
            actions = self.loop.actions[self._saved_actions :]
            session.add_all(
                ActionRow(
                    run_id=self.run_id,
                    **{**asdict(a), "value": None if a.value is None else str(a.value)},
                )
                for a in actions
            )
            if final:  # incidents and decisions change until the end, so they are written once
                for d in self.planner.decisions if self.planner else []:
                    view = clean(decision_view(d))
                    session.add(DecisionRow(run_id=self.run_id, time_s=d.time_s, decision=view))
                for i in self.loop.incidents:
                    values = asdict(i)
                    number = values.pop("id")
                    session.add(IncidentRow(run_id=self.run_id, number=number, **values))
            run = session.get(RunRow, self.run_id)
            if run is not None:
                run.status, run.simulated_s = self.status, self.engine.time_s
                run.manual_actions = self.manual_actions
                if final:
                    run.summary = self.summary()
        self._pending = []
        self._saved_events = len(self.engine.log)
        self._saved_actions = len(self.loop.actions)


def decision_view(d: Decision) -> dict[str, Any]:
    view = asdict(d)
    view["options"] = [{"name": n, "utility": a.utility, **asdict(a)} for n, a in d.options]
    return view


def _outcome_view(outcome: Outcome, reference: Outcome) -> dict[str, Any]:
    """Means, and the range of the difference from no action over the possible futures."""
    changes = {m: outcome.change(reference, m) for m in METRICS}
    return {
        "name": outcome.option.name,
        "actions": [asdict(a) for a in outcome.option.actions],
        "metrics": {m: outcome.mean(m) for m in METRICS},
        "change": {
            m: {"mean": np.mean(v), "low": np.min(v), "high": np.max(v)} for m, v in changes.items()
        },
        "station_load": outcome.station_load.mean(axis=0),
    }
