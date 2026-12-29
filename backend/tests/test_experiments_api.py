"""Experiments through the API: create, run, cancel, continue, compare and export."""

import io
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from backend.app.database import ExperimentRow
from backend.app.main import create_app
from backend.app.settings import Settings
from backend.tests.conftest import make_config


@pytest.fixture
def settings(tmp_path):
    return Settings(database=tmp_path / "test.db", experiments=tmp_path / "experiments",
                    experiment_jobs=2, refresh_hz=20)  # fmt: skip


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings), base_url="http://localhost") as c:
        yield c


def body(**changes):
    config = make_config(duration_s=60).model_dump(mode="json")
    return {
        "name": "try", "controllers": ["none", "reactive"], "proposed": "reactive", "seeds": 2,
        "cases": [{"config": config}],
    } | changes  # fmt: skip


def wait_for(client, number, status):
    for _ in range(6000):  # up to five minutes, for a computer that is busy with other work
        entry = client.get(f"/api/experiments/{number}").json()
        if entry["status"] == status:
            return entry
        time.sleep(0.05)
    raise AssertionError(f"never became {status}: {entry}")


def test_from_plan_to_export(client):
    created = client.post("/api/experiments", json=body())
    assert created.status_code == 201, created.text
    number = created.json()["id"]
    assert client.get(f"/api/experiments/{number}/results").status_code == 409  # nothing to show
    assert client.post(f"/api/experiments/{number}/cancel").status_code == 409
    with client.websocket_connect("/ws/experiments", headers={"Host": "localhost"}) as socket:
        assert socket.receive_json()["experiments"][0]["status"] == "created"
        assert client.post(f"/api/experiments/{number}/start").status_code == 200
        assert socket.receive_json()["experiments"][0]["status"] == "running"
    entry = wait_for(client, number, "finished")
    assert entry["finished"] == entry["total"] == 4
    assert client.post(f"/api/experiments/{number}/start").status_code == 409

    result = client.get(f"/api/experiments/{number}/results").json()
    assert result["data_kind"] == "simulated"
    [case] = result["cases"].values()
    assert case["seeds"] == [1, 2]
    assert set(case["metrics"]["power"]["controllers"]) == {"none", "reactive"}
    assert result["metrics"]["power"]["unit"] == "W"

    export = client.get(f"/api/experiments/{number}/export")
    names = zipfile.ZipFile(io.BytesIO(export.content)).namelist()
    assert {"plan.json", "runs.jsonl", "runs.csv", "report.md"} <= set(names)
    assert client.delete(f"/api/experiments/{number}").status_code == 204
    assert client.get("/api/experiments").json() == []


def test_cancel_and_continue(client):
    config = make_config(duration_s=800).model_dump(mode="json")
    request = body(seeds=4, cases=[{"config": config}])
    number = client.post("/api/experiments", json=request).json()["id"]
    other = client.post("/api/experiments", json=body()).json()["id"]
    client.post(f"/api/experiments/{number}/start")
    assert client.post(f"/api/experiments/{other}/start").status_code == 409  # one at a time
    assert client.delete(f"/api/experiments/{number}").status_code == 409
    client.post(f"/api/experiments/{number}/cancel")
    assert wait_for(client, number, "cancelled")["finished"] < 8
    client.post(f"/api/experiments/{number}/start")
    assert wait_for(client, number, "finished")["finished"] == 8


def test_controllers_have_readable_names(client):
    names = {c["id"]: c["label"] for c in client.get("/api/experiments/controllers").json()}
    assert names["none"] == "A: no control" and "aether6" in names


def test_bad_requests(client):
    def status(**changes):
        return client.post("/api/experiments", json=body(**changes)).status_code

    assert status(controllers=["magic"], proposed="magic") == 422
    assert status(proposed="energy") == 422
    assert status(name="../../x") == 422
    assert status(cases=[{"preset": "nope"}]) == 404
    assert status(cases=[{}]) == 422
    assert status(seeds=0) == 422
    assert client.get("/api/experiments/99").status_code == 404
    assert client.post("/api/experiments/99/start").status_code == 404
    assert client.get("/api/experiments").json() == []


def test_a_stopped_server_marks_its_experiment(client, settings):
    number = client.post("/api/experiments", json=body()).json()["id"]
    with client.app.state.experiments.database.session.begin() as session:
        session.get(ExperimentRow, number).status = "running"
    with TestClient(create_app(settings), base_url="http://localhost") as again:
        assert again.get(f"/api/experiments/{number}").json()["status"] == "interrupted"
        again.post(f"/api/experiments/{number}/start")
        assert wait_for(again, number, "finished")["finished"] == 4
