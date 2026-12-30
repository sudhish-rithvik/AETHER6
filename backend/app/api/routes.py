"""REST endpoints."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Annotated, Any, Literal

import yaml
from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from backend.controllers.base import CONTROLLERS, Action, ActionKind
from backend.controllers.variants import ALL, LEARNED
from backend.digital_twin.counterfactual import Option
from backend.experiments.benchmark import Plan
from backend.experiments.report import LABELS
from backend.rl.policy import FOLDER
from backend.simulation.config import AnyEvent, SimulationConfig, load_config
from backend.simulation.engine import SimulationEngine

from ..database import AnomalyRow, RunRow, ScenarioRow, TelemetryRow, TwinEvaluationRow
from ..experiments import Experiments, Unknown
from ..service import SimulationService, clean, records

router = APIRouter(prefix="/api")


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateRequest(Body):
    """Either a preset name or a full configuration."""

    preset: str | None = None
    config: SimulationConfig | None = None
    seed: int | None = Field(None, ge=0)
    controller: Literal["none", "reactive", "energy", "unified", "aether6"] = "none"


class SpeedRequest(Body):
    speed: float = Field(ge=0, le=1000, description="Simulated s per s; 0 = as fast as possible")


class InjectRequest(Body):
    event: AnyEvent = Field(description="Starts immediately; its time_s is ignored")


class ActionRequest(Body):
    action: Literal["sleep", "wake", "set_tx_power"]
    value: float | None = None


def _service(request: Request) -> SimulationService:
    service: SimulationService = request.app.state.service
    return service


def _presets(request: Request) -> dict[str, SimulationConfig]:
    presets: dict[str, SimulationConfig] = request.app.state.presets
    return presets


# --- simulation -------------------------------------------------------------------------------


@router.post("/simulation/create", tags=["simulation"])
def create(request: Request, body: CreateRequest) -> dict[str, Any]:
    if (body.preset is None) == (body.config is None):
        raise HTTPException(422, "give either a preset or a config")
    config = body.config
    if body.preset is not None:
        config = _presets(request).get(body.preset)
        if config is None:
            raise HTTPException(404, f"unknown preset {body.preset!r}")
    assert config is not None
    if body.seed is not None:
        config = config.model_copy(update={"seed": body.seed})
    _service(request).create(config, body.controller)
    return _service(request).describe()


@router.post("/simulation/{command}", tags=["simulation"])
def control(
    request: Request, command: Literal["start", "pause", "resume", "stop", "reset"]
) -> dict[str, Any]:
    service = _service(request)
    getattr(service, command)()
    return service.describe()


@router.put("/simulation/speed", tags=["simulation"])
def speed(request: Request, body: SpeedRequest) -> dict[str, Any]:
    _service(request).set_speed(body.speed)
    return _service(request).describe()


@router.get("/simulation/status", tags=["simulation"])
def status(request: Request) -> dict[str, Any]:
    return _service(request).describe()


@router.get("/simulation/state", tags=["simulation"])
def state(request: Request) -> dict[str, Any]:
    return _service(request).frame()


@router.get("/simulation/summary", tags=["simulation"])
def summary(request: Request) -> dict[str, Any] | None:
    """Run-level metrics so far, without the warm-up; null during the warm-up."""
    return _service(request).summary()


@router.get("/simulation/config", tags=["simulation"])
def config(request: Request) -> SimulationConfig:
    return _service(request).require_engine().config


@router.post("/events", tags=["simulation"], status_code=202)
def inject(request: Request, body: InjectRequest) -> dict[str, Any]:
    _service(request).inject(body.event)
    return _service(request).describe()


@router.get("/events", tags=["simulation"])
def events(request: Request, since: Annotated[int, Query(ge=0)] = 0) -> list[dict[str, Any]]:
    return _service(request).events_since(since)


@router.get("/controllers", tags=["self-healing"])
def controllers() -> list[str]:
    return list(CONTROLLERS)


@router.get("/incidents", tags=["self-healing"])
def incidents(request: Request) -> list[dict[str, Any]]:
    """What the controller noticed in the current run. Empty without a controller."""
    return _service(request).incidents()


@router.get("/actions", tags=["self-healing"])
def actions(request: Request, since: Annotated[int, Query(ge=0)] = 0) -> list[dict[str, Any]]:
    """What the controller did in the current run, with its reasons."""
    return _service(request).actions_since(since)


class ModeRequest(Body):
    autonomous: bool = Field(description="False: the controller only recommends")


class DecisionRequest(Body):
    decision: int = Field(ge=1)


@router.get("/healing/incidents", tags=["self-healing"])
def healing_incidents(request: Request) -> list[dict[str, Any]]:
    return _service(request).incidents()


@router.get("/healing/actions", tags=["self-healing"])
def healing_actions(request: Request) -> list[dict[str, Any]]:
    return _service(request).actions_since(0)


@router.get("/healing/decisions", tags=["self-healing"])
def healing_decisions(request: Request) -> dict[str, Any]:
    """Every decision of the unified controller, with all options it weighed."""
    return _service(request).healing_state()


@router.put("/healing/mode", tags=["self-healing"])
def healing_mode(request: Request, body: ModeRequest) -> dict[str, Any]:
    """Applies to the current and to all later runs."""
    _service(request).set_autonomous(body.autonomous)
    return {"autonomous": body.autonomous}


@router.post("/healing/evaluate", tags=["self-healing"], status_code=202)
def healing_evaluate(request: Request) -> None:
    """Have the controller weigh its options with the next telemetry sample."""
    _service(request).plan()


@router.post("/healing/execute", tags=["self-healing"])
def healing_execute(request: Request, body: DecisionRequest) -> dict[str, Any]:
    """Carry out a proposal. Only the newest one can still be approved."""
    _service(request).approve(body.decision)
    return _service(request).healing_state()


@router.post("/healing/rollback", tags=["self-healing"])
def healing_rollback(request: Request, body: DecisionRequest) -> dict[str, Any]:
    """Restore the settings from before the newest executed decision."""
    _service(request).revert(body.decision)
    return _service(request).healing_state()


# --- prediction ---------------------------------------------------------------------------------


@router.get("/predictions", tags=["prediction"], include_in_schema=False)  # earlier address
@router.get("/ai/predictions", tags=["prediction"])
def predictions(request: Request) -> dict[str, Any] | None:
    """Null without trained models, and during the first minute of a run."""
    return _service(request).predictions()


@router.get("/ai/anomalies", tags=["prediction"])
def anomalies(request: Request, run_id: str | None = None) -> list[dict[str, Any]]:
    """Unusual stations of a run (default: the current one), at most one entry each 10 s."""
    run = run_id or _service(request).run_id
    with request.app.state.database.session() as session:
        rows = session.scalars(select(AnomalyRow).where(AnomalyRow.run_id == run))
        return [{"time_s": r.time_s, "station": r.station, "score": r.score} for r in rows]


@router.get("/models", tags=["prediction"], include_in_schema=False)  # earlier address
@router.get("/ai/models", tags=["prediction"])
@router.get("/ai/evaluation", tags=["prediction"])
def models(request: Request) -> dict[str, Any] | None:
    """Test results of the trained models; null if none have been trained."""
    path = request.app.state.settings.models / "report.json"
    if _service(request).predictor is None or not path.exists():
        return None
    return dict(json.loads(path.read_text(encoding="utf-8")))


# --- digital twin -----------------------------------------------------------------------------


class TwinAction(Body):
    kind: ActionKind
    station: str
    value: float | str | None = None


class TwinOption(Body):
    name: str = Field(min_length=1, max_length=60)
    actions: list[TwinAction] = Field(min_length=1, max_length=10)


class EvaluateRequest(Body):
    options: list[TwinOption] = Field(max_length=6, description="Compared with doing nothing")
    horizon_s: float = Field(30, ge=5, le=120)
    futures: int = Field(
        8, ge=2, le=16, description="Possible futures that each option is tried in"
    )
    assumed_failures: dict[str, Annotated[float, Field(ge=0, le=120)]] = Field(
        default={}, description="Station: seconds from now until it fails"
    )


@router.get("/twin/state", tags=["digital twin"])
def twin_state(request: Request) -> dict[str, Any] | None:
    """How well the twin follows the network, with every check so far; null without a run."""
    return _service(request).twin_state()


@router.get("/twin/confidence", tags=["digital twin"])
def twin_confidence(request: Request) -> dict[str, Any] | None:
    state = _service(request).twin_state()
    keys = ("time_s", "confidence", "error", "max_error", "degraded")
    return {k: state[k] for k in keys} if state else None


@router.get("/twin/dependencies", tags=["digital twin"])
def twin_dependencies(request: Request) -> dict[str, Any] | None:
    """Who would inherit the load of each station, and which overloads could follow."""
    return _service(request).dependencies()


@router.post("/twin/evaluate", tags=["digital twin"])
def twin_evaluate(request: Request, body: EvaluateRequest) -> dict[str, Any]:
    """Predicts what each option would lead to. Nothing is carried out."""
    options = [
        Option(o.name, tuple(Action(a.kind, a.station, a.value, "what-if") for a in o.actions))
        for o in body.options
    ]
    return _service(request).evaluate(
        options, body.horizon_s, body.futures, dict(body.assumed_failures)
    )


@router.get("/twin/evaluations/{number}", tags=["digital twin"])
def twin_evaluation(request: Request, number: int) -> dict[str, Any]:
    with request.app.state.database.session() as session:
        row = session.get(TwinEvaluationRow, number)
        if row is None:
            raise HTTPException(404, "no such evaluation")
        return {"id": row.id, **row.result}


# --- network ----------------------------------------------------------------------------------


@router.get("/network/topology", tags=["network"])
def topology(request: Request) -> dict[str, Any]:
    engine = _service(request).require_engine()
    topo, bs = engine.topology, engine.stations
    return {
        "run_id": _service(request).run_id,
        "width_m": topo.width_m,
        "height_m": topo.height_m,
        "buildings": clean(topo.buildings),
        "base_stations": [
            {
                "id": name,
                "cell_type": "small" if small else "macro",
                "x_m": float(x),
                "y_m": float(y),
                "min_tx_power_dbm": float(low),
                "max_tx_power_dbm": float(high),
            }
            for name, small, (x, y), low, high in zip(
                bs.ids,
                bs.is_small,
                bs.position,
                bs.min_tx_power_dbm,
                bs.max_tx_power_dbm,
                strict=True,
            )
        ],
        "device_types": engine.devices.class_names,
    }


@router.get("/network/coverage", tags=["network"])
def coverage(
    request: Request, columns: Annotated[int, Query(ge=10, le=100)] = 50
) -> dict[str, Any]:
    """Mean best-server and SINR map at the current load, without shadowing or fading."""
    service = _service(request)
    with service.lock:
        return dict(clean(service.require_engine().coverage_map(columns)))


@router.get("/network/metrics", tags=["network"])
def metrics(request: Request, since: Annotated[int, Query(ge=0)] = 0) -> dict[str, Any]:
    sequence, rows = _service(request).metrics_since(since)
    return {"sequence": sequence, "rows": rows}


@router.get("/network/base-stations", tags=["network"])
def base_stations(request: Request) -> list[dict[str, Any]]:
    sample = _service(request).latest
    return records(sample.base_stations) if sample else []


@router.get("/network/base-stations/{station_id}", tags=["network"])
def base_station(request: Request, station_id: str) -> dict[str, Any]:
    return _one(base_stations(request), "base_station_id", station_id)


@router.post("/network/base-stations/{station_id}/action", tags=["network"])
def act(request: Request, station_id: str, body: ActionRequest) -> dict[str, Any]:
    def apply(engine: SimulationEngine) -> None:
        if body.action == "sleep":
            engine.sleep_station(station_id)
        elif body.action == "wake":
            engine.wake_station(station_id)
        elif body.value is None:
            raise ValueError("set_tx_power needs a value in dBm")
        else:
            engine.set_tx_power(station_id, body.value)

    _service(request).act(apply)
    return _service(request).describe()


@router.get("/network/devices", tags=["network"])
def devices(request: Request) -> list[dict[str, Any]]:
    sample = _service(request).latest
    return records(sample.devices) if sample else []


@router.get("/network/devices/{device_id}", tags=["network"])
def device(request: Request, device_id: str) -> dict[str, Any]:
    return _one(devices(request), "device_id", device_id)


def _one(rows: list[dict[str, Any]], key: str, value: str) -> dict[str, Any]:
    for row in rows:
        if row[key] == value:
            return row
    raise HTTPException(404, f"{value!r} not found")


@router.get("/energy/metrics", tags=["energy"])
def energy(request: Request) -> dict[str, Any]:
    result = _service(request).summary()
    keys = ("energy_kj", "mean_power_w", "energy_efficiency_kbit_per_j")
    station = "energy_kj_per_base_station"
    return {k: result[k] if result else None for k in (*keys, station)}


@router.get("/energy/recommendations", tags=["energy"])
def energy_recommendations(request: Request) -> dict[str, Any] | None:
    """Stations that could sleep or lower their power now, each checked against the constraints."""
    return _service(request).savings()


@router.post("/energy/optimize", tags=["energy"], status_code=202)
def energy_optimize(request: Request) -> None:
    """Have the controller look for savings with the next telemetry sample."""
    _service(request).save_energy()


# --- scenarios --------------------------------------------------------------------------------


@router.get("/presets", tags=["scenarios"])
def presets(request: Request) -> list[dict[str, Any]]:
    return [
        {"id": key, "name": c.name, "description": c.description, "config": c}
        for key, c in _presets(request).items()
    ]


@router.get("/scenarios", tags=["scenarios"])
def scenarios(request: Request) -> list[dict[str, Any]]:
    with request.app.state.database.session() as session:
        rows = session.scalars(select(ScenarioRow).order_by(ScenarioRow.name))
        return [
            {"id": r.id, "name": r.name, "config": r.config, "updated_at": r.updated_at}
            for r in rows
        ]


@router.put("/scenarios", tags=["scenarios"])
def save_scenario(request: Request, body: SimulationConfig) -> dict[str, Any]:
    """Create the scenario, or replace the one with the same name."""
    with request.app.state.database.session.begin() as session:
        row = session.scalar(select(ScenarioRow).where(ScenarioRow.name == body.name))
        if row is None:
            row = ScenarioRow(name=body.name, config={})
            session.add(row)
        row.config = body.model_dump(mode="json")
        session.flush()
        return {"id": row.id, "name": row.name}


@router.delete("/scenarios/{scenario_id}", tags=["scenarios"], status_code=204)
def delete_scenario(request: Request, scenario_id: int) -> None:
    with request.app.state.database.session.begin() as session:
        row = session.get(ScenarioRow, scenario_id)
        if row is None:
            raise HTTPException(404, "scenario not found")
        session.delete(row)


@router.post("/scenarios/validate", tags=["scenarios"])
def validate(body: SimulationConfig) -> SimulationConfig:
    """Return the fully resolved configuration, or 422 with the problems."""
    return body


# --- stored runs ------------------------------------------------------------------------------


@router.get("/runs", tags=["runs"])
def runs(request: Request) -> list[dict[str, Any]]:
    with request.app.state.database.session() as session:
        rows = session.scalars(select(RunRow).order_by(RunRow.created_at.desc()))
        keys = ("id", "name", "seed", "controller", "status", "created_at", "simulated_s")
        more = ("config_sha256", "manual_actions", "summary")
        return [{k: getattr(r, k) for k in (*keys, *more)} for r in rows]


@router.get("/runs/{run_id}/telemetry", tags=["runs"])
def run_telemetry(request: Request, run_id: str, source: str = "network") -> list[dict[str, Any]]:
    with request.app.state.database.session() as session:
        if session.get(RunRow, run_id) is None:
            raise HTTPException(404, "run not found")
        query = select(TelemetryRow.metrics).where(
            TelemetryRow.run_id == run_id, TelemetryRow.source == source
        )
        return list(session.scalars(query.order_by(TelemetryRow.time_s)))


# --- experiments ------------------------------------------------------------------------------


class ExperimentCase(Body):
    """A preset or a full configuration."""

    preset: str | None = None
    config: SimulationConfig | None = None
    conditions: Literal["fixed", "random"] = "fixed"


class ExperimentRequest(Body):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    question: str = Field("", max_length=1000)
    controllers: list[str] = Field(min_length=1, max_length=20)
    proposed: str
    first_seed: int = Field(1, ge=0)
    seeds: int = Field(ge=1, le=200)
    duration_s: float | None = Field(None, gt=0, description="Replaces that of every case")
    cases: list[ExperimentCase] = Field(min_length=1, max_length=40)


def _experiments(request: Request) -> Experiments:
    found: Experiments = request.app.state.experiments
    return found


def _known(action: Callable[[int], Any], number: int) -> Any:
    try:
        return action(number)
    except Unknown as error:
        raise HTTPException(404, f"unknown experiment {number}") from error


@router.post("/experiments", tags=["experiments"], status_code=201)
def create_experiment(request: Request, body: ExperimentRequest) -> dict[str, Any]:
    cases = []
    for case in body.cases:
        if (case.preset is None) == (case.config is None):
            raise HTTPException(422, "each case needs either a preset or a config")
        config = case.config or _presets(request).get(case.preset or "")
        if config is None:
            raise HTTPException(404, f"unknown preset {case.preset!r}")
        values = config.model_dump(mode="json")
        if body.duration_s is not None:
            values["duration_s"] = body.duration_s
        name = config.name + ("_random" if case.conditions == "random" else "")
        cases.append({"name": name, "conditions": case.conditions, "config": values})
    plan = Plan.model_validate(body.model_dump(exclude={"cases", "duration_s"}) | {"cases": cases})
    return _experiments(request).create(plan)


@router.get("/experiments", tags=["experiments"])
def experiments(request: Request) -> list[dict[str, Any]]:
    return _experiments(request).list()


@router.get("/experiments/controllers", tags=["experiments"])
def experiment_controllers() -> list[dict[str, str]]:
    """Baselines, the full system, and versions of it with one part left out."""
    trained = [n for n in LEARNED if (FOLDER / f"{n}.npz").is_file()]
    usable = [n for n in ALL if n not in LEARNED or n in trained]
    return [{"id": n, "label": LABELS.get(n, n)} for n in usable]


@router.get("/experiments/{number}", tags=["experiments"])
def experiment(request: Request, number: int) -> dict[str, Any]:
    return dict(_known(_experiments(request).get, number))


@router.post("/experiments/{number}/start", tags=["experiments"])
def start_experiment(request: Request, number: int) -> dict[str, Any]:
    return dict(_known(_experiments(request).start, number))


@router.post("/experiments/{number}/cancel", tags=["experiments"])
def cancel_experiment(request: Request, number: int) -> dict[str, Any]:
    return dict(_known(_experiments(request).cancel, number))


@router.delete("/experiments/{number}", tags=["experiments"], status_code=204)
def delete_experiment(request: Request, number: int) -> None:
    _known(_experiments(request).delete, number)


@router.get("/experiments/{number}/results", tags=["experiments"])
def experiment_results(request: Request, number: int) -> dict[str, Any]:
    """Means, spreads and paired differences over the runs finished so far."""
    return dict(clean(_known(_experiments(request).results, number)))


@router.get("/experiments/{number}/export", tags=["experiments"])
def export_experiment(request: Request, number: int) -> Response:
    data = _known(_experiments(request).export, number)
    name = f"aether6-experiment-{number}.zip"
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    return Response(data, media_type="application/zip", headers=headers)


def load_presets(folder: Any) -> dict[str, SimulationConfig]:
    paths = [folder / "default.yaml", *sorted((folder / "scenarios").glob("*.yaml"))]
    try:
        return {p.stem: load_config(p) for p in paths}
    except (ValueError, yaml.YAMLError) as error:
        raise RuntimeError(f"cannot load the scenario presets: {error}") from error
