"""The unified controller: scoring, limits, verification, rollback and a person in the loop."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.database import DecisionRow
from backend.app.main import create_app
from backend.app.settings import Settings
from backend.controllers.base import Action, ControlLoop, make_controller
from backend.controllers.energy import EnergySettings
from backend.controllers.risk import Weights, assess
from backend.controllers.unified import (
    Decision,
    UnifiedController,
    UnifiedSettings,
    _Trial,
    failure_probability,
)
from backend.digital_twin.counterfactual import METRICS, Option, Outcome
from backend.simulation.engine import SimulationEngine

from .conftest import make_config

CUT = {"type": "backhaul_degradation", "target": "BS-001", "capacity_factor": 0.02, "time_s": 40}


def outcome(futures: int = 2, **metrics: list[float]) -> Outcome:
    values = np.zeros((futures, len(METRICS)))
    for name, column in metrics.items():
        values[:, METRICS.index(name)] = column
    return Outcome(Option("x"), values, np.zeros((futures, 1)))


def score(option: Outcome, trust: float = 1.0, weights: Weights | None = None, error: float = 0):
    return assess([(1.0, option, outcome())], weights or Weights(), 100, 1, error, trust)


def run(duration_s: float = 100, settings: UnifiedSettings | None = None, **overrides):
    config = make_config(duration_s=duration_s, **overrides)
    # Two futures instead of four, to save time
    controller = UnifiedController(config, settings or UnifiedSettings(futures=2))
    return ControlLoop(SimulationEngine(config), controller), controller


def test_disagreement_between_futures_and_twin_error_lower_the_utility() -> None:
    sure = score(outcome(qos_satisfied_ratio=[0.05, 0.05]))
    unsure = score(outcome(qos_satisfied_ratio=[0.15, -0.05]))
    assert sure.benefit == pytest.approx(5) and unsure.benefit == pytest.approx(5)
    assert unsure.utility < sure.utility
    assert unsure.parts["disruption"] == pytest.approx(0.5 * 2.5)
    assert score(outcome(qos_satisfied_ratio=[0.05, 0.05]), error=1.0).utility < sure.utility
    assert score(outcome(qos_satisfied_ratio=[0.05, 0.05]), trust=0.5).benefit == pytest.approx(2.5)


def test_hard_limits_beat_any_benefit() -> None:
    critical = score(outcome(qos_satisfied_ratio=[0.5, 0.5], critical_availability=[-0.02, -0.02]))
    assert critical.violation and "critical" in critical.violation
    cascade = score(outcome(qos_satisfied_ratio=[0.5, 0.5], overloaded_stations=[1, 0]))
    assert cascade.violation and "overloaded" in cascade.violation


def test_expected_failures_are_weighted_by_their_probability() -> None:
    calm = outcome(qos_satisfied_ratio=[-0.02, -0.02])
    helps = outcome(qos_satisfied_ratio=[0.10, 0.10])
    mixed = assess([(0.75, calm, outcome()), (0.25, helps, outcome())], Weights(), 100, 1, 0)
    assert mixed.benefit == pytest.approx(0.75 * -2 + 0.25 * 10)


def test_failure_probability_falls_with_health() -> None:
    chances = failure_probability(np.array([0.2, 0.5, 0.85, 0.99]))
    assert (np.diff(chances) < 0).all()


def test_backhaul_cut_is_bypassed_and_confirmed() -> None:
    loop, controller = run(events=[CUT])
    while not loop.engine.finished:
        loop.step()
    relays = [a for a in loop.actions if a.kind == "relay_backhaul" and a.station == "BS-001"]
    assert relays and relays[0].outcome == "applied" and relays[0].time_s < 50
    decision = next(d for d in controller.decisions if d.actions and d.time_s > 40)
    assert decision.options and decision.explanation
    assert decision.verification and decision.verification.verdict == "confirmed"


def test_nothing_happens_without_a_reason() -> None:
    loop, controller = run(60, traffic={"scale": 0.5})
    while not loop.engine.finished:
        loop.step()
    assert not loop.actions and not controller.decisions


def test_a_twin_out_of_step_hands_over_to_the_rules() -> None:
    loop, controller = run(events=[CUT])
    judge = controller.twin._judge

    def unreliable() -> None:
        judge()
        controller.twin.degraded = True

    controller.twin._judge = unreliable  # type: ignore[method-assign]
    while not loop.engine.finished:
        loop.step()
    assert loop.actions and {d.mode for d in controller.decisions} == {"rules"}


def test_a_harmful_action_is_undone() -> None:
    """The twin is made to promise a gain from an action that in truth cuts a station off."""
    loop, controller = run(120)  # calm, so that no real incident interferes
    bad = Action("relay_backhaul", "BS-001", "BS-002", "test")
    while loop.engine.time_s < 30:
        loop.step()
    loop.perform([bad])
    controller._undo[1] = [Action("relay_backhaul", "BS-001", None, "undo")]
    decision = Decision(1, 30, "test", "twin", "bad idea", "", [bad], status="executed")
    controller.decisions = [decision]
    controller._trial = _Trial(decision, 50, controller._undo[1], np.full(4, 130.0), 5.0)
    while loop.engine.time_s < 52:
        loop.step()
    assert decision.status == "rolled back"
    assert decision.verification and decision.verification.verdict == "rolled back"
    assert loop.engine.stations.relay_via[0] == -1
    assert controller._blocked["BS-001", "relay_backhaul"] > 100  # not tried again at once


def test_person_in_the_loop() -> None:
    loop, controller = run(events=[CUT])
    controller.autonomous = False
    while not any(d.status == "proposed" for d in controller.decisions):
        loop.step()
        assert not loop.engine.finished
    decision = controller.decisions[-1]
    assert not loop.actions
    loop.perform(controller.approve(decision.id))
    assert loop.actions and decision.status == "executed"
    with pytest.raises(ValueError, match="not waiting"):
        controller.approve(decision.id)
    loop.perform(controller.revert(decision.id))
    assert decision.status == "rolled back"
    assert loop.engine.stations.relay_via[0] == -1


def test_command_limit_and_cooldown() -> None:
    _, controller = run(settings=UnifiedSettings(max_commands=2))
    commands = [Action("set_cell_offset", f"BS-00{i}", -3.0, "") for i in (1, 2, 3)]
    assert len(controller._allowed(0, commands)) == 2
    controller._note(0, commands[:1])
    assert commands[0] not in controller._allowed(10, commands)
    assert commands[0] in controller._allowed(70, commands)


def test_runs_are_reproducible() -> None:
    results = []
    for _ in range(2):
        loop, _ = run(events=[CUT])
        while not loop.engine.finished:
            loop.step()
        results.append((loop.engine.metrics.summary(), loop.actions))
    assert results[0] == results[1]


def test_overload_can_spread_only_if_enabled() -> None:
    trips = {}
    for enabled in (False, True):
        overload = {"enabled": enabled, "time_to_trip_s": 20, "restart_s": 30}
        engine = SimulationEngine(
            make_config(duration_s=100, traffic={"scale": 6}, overload=overload)
        )
        while not engine.finished:
            engine.step()
        trips[enabled] = engine.metrics.overload_trips
        failed = sum(e.type == "bs_failed" for e in engine.log)
        assert failed == trips[enabled]
    assert trips[False] == 0 and trips[True] > 0


def test_decisions_over_the_api(tmp_path: Path) -> None:
    settings = Settings(database=tmp_path / "a.sqlite", models=tmp_path)
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        config = make_config(duration_s=100, events=[CUT]).model_dump(mode="json")
        client.put("/api/healing/mode", json={"autonomous": False})
        client.post("/api/simulation/create", json={"config": config, "controller": "unified"})
        assert client.post("/api/healing/evaluate").status_code == 409  # not running yet
        client.put("/api/simulation/speed", json={"speed": 20})
        client.post("/api/simulation/start")

        def proposal() -> int | None:
            decisions = client.get("/api/healing/decisions").json()["decisions"]
            waiting = [d["id"] for d in decisions if d["status"] == "proposed" and d["time_s"] > 40]
            return waiting[-1] if waiting else None

        for _ in range(400):
            if (number := proposal()) is not None:
                break
            time.sleep(0.05)
        client.post("/api/simulation/pause")
        number = proposal() or number
        assert client.get("/api/healing/actions").json() == []
        assert client.post("/api/healing/execute", json={"decision": 999}).status_code == 422
        state = client.post("/api/healing/execute", json={"decision": number}).json()
        assert state["decisions"][-1]["status"] == "executed"
        assert client.get("/api/healing/actions").json()[0]["outcome"] == "applied"
        state = client.post("/api/healing/rollback", json={"decision": number}).json()
        assert state["decisions"][-1]["status"] == "rolled back"
        graph = client.get("/api/twin/dependencies").json()
        assert len(graph["chains"]) == len(graph["base_station_ids"])
        savings = client.get("/api/energy/recommendations").json()
        assert savings["options"] and all("saved_w" in o for o in savings["options"])
        assert client.post("/api/energy/optimize").status_code == 422  # healing only
        client.post("/api/simulation/stop")
        database = client.app.state.database  # type: ignore[attr-defined]
        with database.session() as session:
            stored = session.scalars(select(DecisionRow)).all()
        assert len(stored) == len(state["decisions"]) and stored[-1].decision["options"]


def quiet(duration_s: float = 200, energy: EnergySettings | None = None, **overrides):
    settings = UnifiedSettings(futures=2, energy=energy or EnergySettings())
    return run(duration_s, settings, traffic={"scale": 0.3}, **overrides)


def test_energy_is_saved_when_it_is_quiet() -> None:
    loop, controller = quiet()
    always_on = SimulationEngine(loop.engine.config)
    while not loop.engine.finished:
        loop.step()
        always_on.step()
    saved, plain = loop.engine.metrics.summary(), always_on.metrics.summary()
    assert saved["mean_power_w"] < plain["mean_power_w"] - 20
    assert saved["qos_satisfied_ratio"] > plain["qos_satisfied_ratio"] - 0.005
    decision = next(d for d in controller.decisions if d.chosen.startswith("sleep"))
    assert decision.mode == "energy" and "Saves" in decision.explanation


def test_no_sleep_if_a_later_failure_would_hurt_too_much() -> None:
    strict = EnergySettings(max_failure_loss=-1)  # nothing is ever safe enough
    loop, controller = quiet(energy=strict)
    while not loop.engine.finished:
        loop.step()
    assert not loop.actions
    assert "failure elsewhere" in controller.decisions[0].explanation


@pytest.mark.parametrize(
    "event",
    [
        {"type": "traffic_scale", "factor": 12, "time_s": 150},
        {"type": "bs_failure", "target": "BS-001", "time_s": 150},
    ],
)
def test_sleeping_stations_are_called_back(event: dict[str, object]) -> None:
    loop, controller = quiet(240, events=[event])
    while not loop.engine.finished:
        loop.step()
    asleep = [a for a in loop.actions if a.kind == "sleep" and a.time_s < 150]
    woken = [a for a in loop.actions if a.kind == "wake" and a.time_s > 150]
    assert asleep and woken and woken[0].time_s < 175
    assert any(d.mode == "precaution" for d in controller.decisions)


def test_energy_rules_follow_the_load() -> None:
    config = make_config(
        duration_s=300,
        traffic={"scale": 0.2},
        events=[{"type": "traffic_scale", "factor": 20, "time_s": 150}],
    )
    loop = ControlLoop(SimulationEngine(config), make_controller("energy", config))
    while not loop.engine.finished:
        loop.step()
    kinds = [a.kind for a in loop.actions]
    assert kinds[0] == "sleep" and "wake" in kinds
    assert all(a.outcome == "applied" for a in loop.actions)
