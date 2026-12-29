"""The digital twin: what it may know, how it follows the network, and its what-ifs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.settings import Settings
from backend.controllers.base import Action, execute, observation
from backend.digital_twin.cascade import dependencies
from backend.digital_twin.counterfactual import METRICS, Option, evaluate
from backend.digital_twin.state_manager import StateManager
from backend.digital_twin.synchronization import Check, DigitalTwin
from backend.experiments.twin_accuracy import Job, TwinSettings, run_one, summarise_runs
from backend.simulation.base_station import BSMode
from backend.simulation.engine import SimulationEngine

from .conftest import make_config


def follow(count: int, believed: dict[str, Any] | None = None, **overrides: Any) -> Any:
    config = make_config(duration_s=300, **overrides)
    engine = SimulationEngine(config)
    twin = DigitalTwin(
        StateManager(make_config(duration_s=300, **overrides, **(believed or {})), 7)
    )
    for _ in range(count):
        sample = engine.step()
        assert sample is not None
        twin.observe(observation(sample))
    return engine, twin


def act(kind: Any, station: str, value: float | str | None = None) -> Option:
    return Option(kind, (Action(kind, station, value, "test"),))


def test_twin_knows_neither_the_future_nor_hidden_settings() -> None:
    failure = [{"type": "bs_failure", "target": "BS-001", "time_s": 35}]
    _, plain = follow(30)
    _, doomed = follow(30, events=failure)  # looks the same until second 35
    options = [Option("nothing")]
    [a], [b] = plain.evaluate(options, 20), doomed.evaluate(options, 20)
    np.testing.assert_array_equal(a.values, b.values)
    inside = doomed.state.engine
    assert len(inside.config.events) == 0 and inside.config.traffic.scale == 1
    assert inside.config.seed != make_config().seed


def test_evaluation_changes_neither_the_network_nor_the_twin() -> None:
    engine, twin = follow(30)
    before = engine.stations.mode.copy(), engine.time_s, twin.state.engine.time_s
    position = twin.state.engine.devices.position.copy()
    nothing, same, asleep = twin.evaluate(
        [Option("nothing"), Option("again"), act("sleep", "BS-002")], 10
    )
    assert (engine.stations.mode == before[0]).all()
    assert (engine.time_s, twin.state.engine.time_s) == before[1:]
    np.testing.assert_array_equal(twin.state.engine.devices.position, position)
    assert (twin.state.engine.stations.mode == BSMode.ACTIVE).all()
    # Equal options get equal futures, so every difference comes from the action
    np.testing.assert_array_equal(nothing.values, same.values)
    assert (asleep.change(nothing, "power_w") < -50).all()
    # The futures do differ from one another
    assert nothing.values[:, METRICS.index("throughput_mbps")].std() > 0


def test_twin_copies_the_observable_state() -> None:
    engine, twin = follow(20)
    execute(engine, Action("sleep", "BS-003", None, ""))
    execute(engine, Action("set_tx_power", "BS-002", 40.0, ""))
    execute(engine, Action("relay_backhaul", "BS-004", "BS-001", ""))
    for _ in range(3):
        twin.observe(observation(engine.step()))
    execute(engine, Action("wake", "BS-003", None, ""))
    for _ in range(4):
        twin.observe(observation(engine.step()))
    real, copy = engine.stations, twin.state.engine.stations
    np.testing.assert_array_equal(copy.mode, real.mode)
    assert copy.mode[2] == BSMode.WAKING
    assert copy.wake_remaining_s[2] == pytest.approx(real.wake_remaining_s[2], abs=1.01)
    np.testing.assert_array_equal(copy.tx_power_dbm, real.tx_power_dbm)
    np.testing.assert_array_equal(copy.relay_via, real.relay_via)
    np.testing.assert_array_equal(twin.state.engine.devices.serving, engine.devices.serving)
    # The strength of the serving links is measured, not guessed
    rows = np.flatnonzero(engine.devices.serving >= 0)
    cell = engine.devices.serving[rows]
    ours = twin.state.sample(0)._mean_received_power_w()[rows, cell]
    np.testing.assert_allclose(ours, engine._mean_received_power_w()[rows, cell], rtol=0.02)


def test_unknown_links_are_never_better_than_a_device_would_accept() -> None:
    _, twin = follow(30)
    state = twin.state
    least = state._least_shadowing()
    draws = np.stack([state._draw_shadowing(np.random.default_rng(i)) for i in range(400)])
    assert (draws >= least - 1e-6).all()
    # The closed-form expectation agrees with the draws
    drawn = 10 ** (-state._sigma * draws / 10)
    ratio = drawn.mean(axis=0) / state._mean_shadow_factor()
    assert np.median(ratio) == pytest.approx(1, abs=0.03)


def test_assumed_failure_and_impossible_actions() -> None:
    _, twin = follow(20)
    [fine] = evaluate(twin.state, [Option("nothing")], 15, 3)
    [down] = evaluate(twin.state, [Option("nothing")], 15, 3, {"BS-001": 5})
    assert (down.change(fine, "power_w") < -40).all()
    assert (down.change(fine, "dropped_connections") > 0).all()
    with pytest.raises(ValueError, match="not sleeping"):
        evaluate(twin.state, [act("wake", "BS-001")], 10, 2)
    with pytest.raises(ValueError, match="unknown base station"):
        evaluate(twin.state, [Option("nothing")], 10, 2, {"BS-999": 1})


def test_twin_notices_wrong_beliefs() -> None:
    _, right = follow(90, traffic__scale=2.5)
    _, wrong = follow(90, traffic__scale=2.5, believed={"radio__shannon_attenuation": 0.25})
    assert not right.degraded and right.confidence > 0.6
    assert any(c.error > 0.1 for c in wrong.checks) and wrong.confidence < right.confidence


def test_degraded_state_has_hysteresis_and_speeds_up_learning() -> None:
    _, twin = follow(50)
    level = twin.settings.max_error
    for error, expected in ((3 * level, True), (0.9 * level, True), (0.5 * level, False)):
        twin._recent.clear()
        twin._recent.append(Check(0.0, error, error, error, 0.0))
        twin._judge()
        assert twin.degraded is expected
        assert twin.state.recalibrating is expected
        assert twin.confidence == pytest.approx(np.clip(1 - error / (2 * level), 0, 1))


def test_an_intervention_cancels_the_pending_check() -> None:
    engine, twin = follow(25)
    count = len(twin.checks)
    execute(engine, Action("set_cell_offset", "BS-001", -3.0, ""))
    for _ in range(9):
        assert twin.observe(observation(engine.step())) is None
    assert len(twin.checks) == count
    for _ in range(4):
        twin.observe(observation(engine.step()))
    assert len(twin.checks) == count + 1


def test_forecasts_can_be_postponed() -> None:
    engine, twin = follow(21)
    made, checks = twin.forecasts, len(twin.checks)
    for _ in range(30):
        twin.observe(observation(engine.step()), forecast=False)
    assert twin.forecasts == made and len(twin.checks) == checks + 1  # only the pending one
    for _ in range(11):
        twin.observe(observation(engine.step()))
    assert twin.forecasts > made and len(twin.checks) == checks + 2


def test_capacity_estimate_reveals_wear_that_sensors_miss() -> None:
    wear = {"type": "bs_degradation", "target": "BS-001", "time_s": 5, "time_to_failure_s": 20,
            "lowest_health": 0.2, "sensor_visibility": 0.0}  # fmt: skip
    engine, twin = follow(90, events=[wear], traffic__scale=2)
    assert engine.stations.health[0] == pytest.approx(0.2)
    assert twin.state.engine.stations.health[0] > 0.9  # the sensor sees nothing
    assert twin.state._capacity[0] == pytest.approx(1 - 0.5 * 0.8, abs=0.06)
    assert twin.state._capacity[1:] == pytest.approx(1, abs=0.06)


def test_accuracy_experiment_scores_known_effects() -> None:
    config = make_config(duration_s=80, traffic__scale=2)
    result = run_one(Job(config, config, TwinSettings(horizon_s=10, futures=3)))
    assert len(result["choices"]) == 1 and len(result["effects"]) >= 4
    for choice in result["choices"]:
        assert choice["best"] >= max(choice["twin"], choice["nothing"])
    asleep = next(e for e in result["effects"] if e["option"] == "sleep")
    assert asleep["power_w"]["true"] < 0 and asleep["power_w"]["predicted"] < 0
    summary = summarise_runs([result])
    assert summary["choice"]["twin"] >= 0


def test_twin_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(database=tmp_path / "t.db", models=tmp_path / "none")
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        config = make_config(duration_s=60).model_dump(mode="json")
        client.post("/api/simulation/create", json={"config": config})
        body: dict[str, Any] = {
            "options": [{"name": "nap", "actions": [{"kind": "sleep", "station": "BS-002"}]}],
            "horizon_s": 5,
            "futures": 2,
        }
        assert client.post("/api/twin/evaluate", json=body).status_code == 409
        monkeypatch.setattr("backend.app.service.FORECAST_EVERY_S", 0)
        client.put("/api/simulation/speed", json={"speed": 0})
        client.post("/api/simulation/start")
        for _ in range(2000):
            if client.get("/api/simulation/status").json()["status"] == "finished":
                break
        assert client.get("/api/twin/confidence").json()["confidence"] > 0.5
        assert len(client.get("/api/twin/state").json()["checks"]) == 5
        answer = client.post("/api/twin/evaluate", json=body).json()
        assert [o["name"] for o in answer["options"]] == ["No action", "nap"]
        assert answer["options"][1]["change"]["power_w"]["high"] < 0
        assert client.get(f"/api/twin/evaluations/{answer['id']}").json() == answer
        assert client.get("/api/twin/evaluations/999").status_code == 404
        # Nothing was carried out
        stations = client.get("/api/simulation/state").json()["base_stations"]
        assert all(s["state"] == "active" for s in stations)
        for bad in (
            {"horizon_s": 5000},
            {"futures": 1000},
            {"assumed_failures": {"BS-999": 5}},
            {"options": [{"name": "x", "actions": [{"kind": "wake", "station": "BS-001"}]}]},
        ):
            assert client.post("/api/twin/evaluate", json={**body, **bad}).status_code == 422


def test_dependency_graph() -> None:
    engine, twin = follow(30, traffic={"scale": 1.5})
    graph = dependencies(twin.state)
    assert [c.station for c in graph.chains] == engine.stations.ids
    np.testing.assert_allclose(np.diag(graph.spill), 0)
    for i, chain in enumerate(graph.chains):
        assert chain.load_after[i] == 0  # it is gone
        others = np.arange(len(graph.ids)) != i
        gained = (chain.load_after - graph.load)[others]
        np.testing.assert_allclose(gained, graph.spill[i][others], atol=1e-9)
    # With a low limit every failure topples more stations, and none of them twice
    for chain in dependencies(twin.state, limit=0.05).chains:
        assert chain.followers and len({chain.station, *chain.followers}) == 1 + len(
            chain.followers
        )


def test_relayed_station_falls_with_its_helper() -> None:
    engine, twin = follow(20)
    engine.relay_backhaul("BS-001", "BS-002")
    sample = engine.step()
    assert sample is not None
    twin.observe(observation(sample))
    chain = next(c for c in dependencies(twin.state).chains if c.station == "BS-002")
    assert chain.load_after[0] == 0
