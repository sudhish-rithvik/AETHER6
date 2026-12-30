"""API, database, streaming and local-server security."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from backend.app.database import ActionRow, Database, IncidentRow, PredictionRow, RunRow
from backend.app.main import create_app
from backend.app.settings import Settings
from backend.intelligence.registry import Prediction

from .conftest import make_config

LOCAL = {"Host": "localhost"}  # the test client otherwise names itself "testserver"


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(database=tmp_path / "test.db", refresh_hz=20, kept_runs=3)
    with TestClient(create_app(settings), base_url="http://localhost") as c:
        yield c


def load(client: TestClient, **overrides: Any) -> dict[str, Any]:
    config = make_config(**overrides).model_dump(mode="json")
    response = client.post("/api/simulation/create", json={"config": config})
    assert response.status_code == 200, response.text
    return dict(response.json())


def wait_for(client: TestClient, status: str) -> dict[str, Any]:
    for _ in range(400):
        state = client.get("/api/simulation/status").json()
        if state["status"] == status:
            return dict(state)
        time.sleep(0.025)
    raise AssertionError(f"never became {status}: {state}")


def run_to_end(client: TestClient) -> None:
    client.put("/api/simulation/speed", json={"speed": 0})
    assert client.post("/api/simulation/start").status_code == 200
    wait_for(client, "finished")


def test_full_run_is_served_and_stored(client: TestClient) -> None:
    run = load(client)
    run_to_end(client)
    assert client.get("/api/simulation/status").json()["time_s"] == 60
    assert len(client.get("/api/network/base-stations").json()) == 7
    assert len(client.get("/api/network/devices").json()) == 150
    assert client.get("/api/network/base-stations/BS-003").json()["base_station_id"] == "BS-003"
    assert client.get("/api/network/devices/UE-9999").status_code == 404
    rows = client.get("/api/network/metrics").json()["rows"]
    assert [r["timestamp_s"] for r in rows] == list(range(1, 61))
    stored = client.get("/api/runs").json()[0]
    assert (stored["id"], stored["status"]) == (run["run_id"], "finished")
    assert stored["summary"] == client.get("/api/simulation/summary").json()
    assert client.get(f"/api/runs/{run['run_id']}/telemetry").json() == rows
    station = client.get(f"/api/runs/{run['run_id']}/telemetry", params={"source": "BS-001"})
    assert len(station.json()) == 60


def test_api_run_matches_the_command_line_engine(client: TestClient) -> None:
    from backend.simulation.engine import SimulationEngine

    load(client)
    run_to_end(client)
    engine = SimulationEngine(make_config())
    engine.run()
    served = client.get("/api/simulation/summary").json()
    assert served["throughput_mbps"] == pytest.approx(engine.metrics.summary()["throughput_mbps"])


def test_lifecycle_and_conflicts(client: TestClient) -> None:
    load(client, duration_s=100_000)
    client.put("/api/simulation/speed", json={"speed": 100})
    assert client.post("/api/simulation/pause").status_code == 409
    client.post("/api/simulation/start")
    time.sleep(0.3)
    client.post("/api/simulation/pause")
    paused = client.get("/api/simulation/status").json()["time_s"]
    time.sleep(0.15)
    assert client.get("/api/simulation/status").json()["time_s"] == paused > 0
    client.post("/api/simulation/resume")
    time.sleep(0.2)
    assert client.get("/api/simulation/status").json()["time_s"] > paused
    assert client.post("/api/simulation/stop").json()["status"] == "stopped"
    assert client.post("/api/simulation/start").status_code == 409
    assert client.post("/api/simulation/reset").json()["time_s"] == 0


def test_speed_is_respected(client: TestClient) -> None:
    load(client, duration_s=100_000)
    client.put("/api/simulation/speed", json={"speed": 20})
    client.post("/api/simulation/start")
    time.sleep(1)  # the first second also has to start everything up
    begin, start = time.perf_counter(), client.get("/api/simulation/status").json()["time_s"]
    time.sleep(1)
    simulated = client.get("/api/simulation/status").json()["time_s"] - start
    assert simulated / (time.perf_counter() - begin) == pytest.approx(20, rel=0.25)


def test_injected_failure_and_station_actions(client: TestClient) -> None:
    load(client)
    event = {"type": "bs_failure", "target": "BS-001", "time_s": 0}
    assert client.post("/api/events", json={"event": event}).status_code == 202
    url = "/api/network/base-stations/BS-002/action"
    assert client.post(url, json={"action": "sleep"}).status_code == 200
    assert client.post(url, json={"action": "sleep"}).status_code == 422
    assert client.post(url, json={"action": "set_tx_power", "value": 99}).status_code == 422
    unknown = {**event, "target": "BS-999"}
    assert client.post("/api/events", json={"event": unknown}).status_code == 422
    run_to_end(client)
    states = [b["state"] for b in client.get("/api/network/base-stations").json()]
    assert states[:3] == ["failed", "sleeping", "active"]
    assert "bs_failed" in [e["type"] for e in client.get("/api/events").json()]
    assert client.get("/api/runs").json()[0]["manual_actions"] == 2


def test_controller_heals_and_explains_itself(client: TestClient) -> None:
    assert client.get("/api/controllers").json() == [
        "none",
        "reactive",
        "energy",
        "unified",
        "aether6",
    ]
    cut = {
        "type": "backhaul_degradation",
        "target": "BS-003",
        "capacity_factor": 0.0,
        "time_s": 10,
        "duration_s": 20,
    }
    config = make_config(events=[cut]).model_dump(mode="json")
    body = {"config": config, "controller": "reactive"}
    assert client.post("/api/simulation/create", json=body).json()["controller"] == "reactive"
    with client.websocket_connect("/ws/healing", headers=LOCAL) as healing:
        assert healing.receive_json()["incidents"] == []
        run_to_end(client)
        incidents: list[Any] = []
        actions: list[Any] = []
        while not incidents or incidents[0]["closed_s"] is None or len(actions) < 2:
            message = healing.receive_json()
            incidents, actions = message["incidents"], actions + message["actions"]
    assert [(i["kind"], i["station"]) for i in incidents] == [("backhaul_fault", "BS-003")]
    assert [a["kind"] for a in actions] == ["relay_backhaul"] * 2
    assert actions[0]["incident"] == incidents[0]["id"] and actions[1]["value"] is None
    assert client.get("/api/incidents").json() == incidents
    assert client.get("/api/actions", params={"since": 1}).json() == actions[1:]
    database = client.app.state.database  # type: ignore[attr-defined]
    with database.session() as session:
        assert len(session.scalars(select(IncidentRow)).all()) == 1
        assert len(session.scalars(select(ActionRow)).all()) == 2
    assert client.get("/api/runs").json()[0]["controller"] == "reactive"
    client.post("/api/simulation/reset")
    assert client.get("/api/simulation/status").json()["controller"] == "reactive"
    assert client.get("/api/incidents").json() == []


def test_database_from_before_controllers_still_opens(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    Database(path).close()
    with sqlite3.connect(path) as raw:
        raw.execute("ALTER TABLE simulation_runs DROP COLUMN controller")
        raw.execute(
            "INSERT INTO simulation_runs (id, name, seed, status, config, config_sha256, "
            "created_at, simulated_s, manual_actions) VALUES ('a','n',1,'stopped','{}','x','t',0,0)"
        )
    database = Database(path)
    with database.session() as session:
        assert session.get(RunRow, "a").controller == "none"
    database.close()


def test_coverage_map_follows_the_network(client: TestClient) -> None:
    load(client)
    before = client.get("/api/network/coverage", params={"columns": 20}).json()
    assert len(before["sinr_db"]) == before["rows"] * 20 == 400
    client.post("/api/network/base-stations/BS-001/action", json={"action": "sleep"})
    after = client.get("/api/network/coverage", params={"columns": 20}).json()
    assert 0 in before["server"] and 0 not in after["server"]


def test_streams(client: TestClient) -> None:
    load(client)
    with (
        client.websocket_connect("/ws/network", headers=LOCAL) as network,
        client.websocket_connect("/ws/telemetry", headers=LOCAL) as telemetry,
        client.websocket_connect("/ws/events", headers=LOCAL) as events,
    ):
        assert network.receive_json()["simulation"]["status"] == "ready"
        event = {"type": "bs_failure", "target": "BS-001", "time_s": 0}
        client.post("/api/events", json={"event": event})
        run_to_end(client)
        rows: list[Any] = []
        while len(rows) < 60:
            rows += telemetry.receive_json()["rows"]
        assert [r["timestamp_s"] for r in rows] == list(range(1, 61))
        assert events.receive_json()["events"][0]["type"] == "event_started"
        while (frame := network.receive_json())["simulation"]["status"] != "finished":
            pass
        assert len(frame["base_stations"]) == 7


def test_scenarios_can_be_saved_replaced_and_deleted(client: TestClient) -> None:
    config = make_config(name="mine").model_dump(mode="json")
    first = client.put("/api/scenarios", json=config).json()
    second = client.put("/api/scenarios", json={**config, "seed": 9}).json()
    assert first["id"] == second["id"]
    (row,) = client.get("/api/scenarios").json()
    assert row["config"]["seed"] == 9
    assert client.post("/api/simulation/create", json={"config": row["config"]}).status_code == 200
    assert client.delete(f"/api/scenarios/{row['id']}").status_code == 204
    assert client.get("/api/scenarios").json() == []


def test_invalid_input_is_rejected(client: TestClient) -> None:
    config = make_config().model_dump(mode="json")
    for body in (
        {},
        {"preset": "default", "config": config},
        {"config": {**config, "unknown": 1}},
        {"config": {**config, "duration_s": -1}},
    ):
        assert client.post("/api/simulation/create", json=body).status_code == 422
    client.app.state.service.max_links = 100  # type: ignore[attr-defined]
    assert client.post("/api/simulation/create", json={"config": config}).status_code == 422
    assert client.post("/api/simulation/create", json={"preset": "nope"}).status_code == 404


def test_other_websites_cannot_control_the_server(client: TestClient) -> None:
    evil = {"Origin": "https://evil.example"}
    assert client.post("/api/simulation/start", headers=evil).status_code == 403
    assert client.get("/api/simulation/status").json()["status"] == "ready"
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/ws/network", headers={**LOCAL, **evil}),
    ):
        pass
    rebound = client.get("/api/simulation/status", headers={"Host": "evil.example"})
    assert rebound.status_code == 400
    good = {"Origin": "http://localhost:5173"}
    assert client.post("/api/simulation/start", headers=good).status_code == 200


def test_old_runs_are_pruned(client: TestClient) -> None:
    ids = [load(client)["run_id"] for _ in range(5)]
    stored = {r["id"] for r in client.get("/api/runs").json()}
    assert len(stored) == 3
    assert ids[-1] in stored


class FakePredictor:
    """Finds station 2 unusual, always."""

    settings: ClassVar[dict[str, Any]] = {"failure_horizon_s": 60}
    threshold = 0.1

    def reset(self) -> None: ...

    def observe(self, table: Any) -> None: ...

    def window(self) -> tuple[Any, Any]:
        return (), ()

    def predict_from(self, _: Any, table: Any) -> Prediction:
        n = len(table["state"])
        score = np.where(np.arange(n) == 1, 1.5, 0.2)
        loads = np.full((n, 3), 0.5)
        return Prediction(float(table["timestamp_s"][0]), np.zeros(n), loads, loads, score)


def test_predictions_and_anomalies_are_stored(client: TestClient) -> None:
    client.app.state.service.predictor = FakePredictor()  # type: ignore[attr-defined]
    run = load(client)
    assert client.get("/api/ai/anomalies").json() == []
    run_to_end(client)
    for _ in range(3):  # the same moment is stored once
        assert client.get("/api/ai/predictions").json()["data_kind"] == "predicted"
    [found] = client.get(f"/api/ai/anomalies?run_id={run['run_id']}").json()
    assert found == {"time_s": 60, "station": "BS-002", "score": 1.5}
    with client.app.state.database.session() as session:  # type: ignore[attr-defined]
        assert len(list(session.scalars(select(PredictionRow)))) == 1
