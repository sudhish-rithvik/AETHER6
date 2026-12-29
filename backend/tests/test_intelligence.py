"""Datasets, features without leakage, evaluation metrics, training and live prediction."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app.database import Database
from backend.app.main import create_app
from backend.app.service import SimulationService
from backend.app.settings import Settings
from backend.cli import main
from backend.intelligence import evaluation as ev
from backend.intelligence.datasets import generate, load, random_scenario, simulate, to_run
from backend.intelligence.features import (
    CHANNELS,
    FEATURES,
    WINDOW,
    build_features,
    neighbour_index,
)
from backend.intelligence.registry import Prediction, Predictor
from backend.intelligence.sequence import SequenceModel, available, windows
from backend.intelligence.training import failure_label, rows
from backend.simulation.engine import SimulationEngine

from .conftest import make_config, steps

# --- fault patterns ---------------------------------------------------------------------------


def wear(**values: Any) -> SimulationEngine:
    event = {"type": "bs_degradation", "target": "BS-001", "time_s": 0, "time_to_failure_s": 40}
    return SimulationEngine(make_config(events=[{**event, **values}]))


def test_station_fails_at_its_hidden_health_level() -> None:
    engine = wear(shape=2, failure_health=0.75)  # 1 - (t/40)^2 = 0.75 at t = 20
    steps(engine, 20)
    assert not (engine.stations.mode == 3).any()
    steps(engine, 1)
    assert engine.stations.mode[0] == 3


def test_harmless_wear_never_fails_and_blind_sensors_show_nothing() -> None:
    engine = wear(lowest_health=0.5, sensor_visibility=0)
    steps(engine, 60)
    assert engine.stations.mode[0] == 0 and engine.stations.health[0] == 0.5
    assert engine.stations.sensed_health[0] == 1


# --- features and labels ----------------------------------------------------------------------


@pytest.fixture
def series() -> np.ndarray:
    return np.random.default_rng(0).normal(size=(100, 4, len(CHANNELS)))


def test_features_do_not_see_the_future(series: np.ndarray) -> None:
    neighbours = np.array([[1, 2, 3], [0, 2, 3], [0, 1, 3], [0, 1, 2]])
    full = build_features(series, neighbours)
    assert full.shape == (100 - WINDOW + 1, 4, len(FEATURES))
    changed = series.copy()
    changed[80:] = 1e6
    np.testing.assert_array_equal(
        build_features(changed, neighbours)[: 80 - WINDOW + 1], full[: 80 - WINDOW + 1]
    )
    # A window on its own gives the same values as the whole run
    np.testing.assert_allclose(build_features(series[10:75], neighbours)[-1], full[74 - WINDOW + 1])


def test_feature_values_by_hand() -> None:
    data = np.zeros((WINDOW, 2, len(CHANNELS)))
    data[:, 0, 0] = 3 * np.arange(WINDOW)
    x = build_features(data, np.array([[1], [0]]))[0, 0]
    value = dict(zip(FEATURES, x, strict=True))
    assert value["health_reading.now"] == 177
    assert value["health_reading.mean10"] == pytest.approx(177 - 13.5)
    assert value["health_reading.slope30"] == pytest.approx(3)


def test_inputs_contain_no_truth_and_no_identity() -> None:
    table = simulate(random_scenario(make_config(duration_s=130), 1))
    labels = {c for c in table.column_names if c.startswith("label_")}
    assert labels == {"label_failed", "label_health", "label_backhaul", "label_interference"}
    assert not set(CHANNELS) & (labels | {"station", "time_s", "x_m", "y_m", "active"})
    # Follows true health without noise, so it would give hidden faults away
    assert "available_bandwidth_mhz" not in CHANNELS


def test_nearest_neighbours() -> None:
    position = np.array([[0, 0], [1, 0], [5, 0], [6, 0], [20, 0]], dtype=float)
    assert neighbour_index(position)[0].tolist() == [1, 2, 3]
    assert neighbour_index(position[:2]).tolist() == [[1], [0]]


def test_failure_label_marks_only_the_time_before_a_failure() -> None:
    config = make_config(
        duration_s=130,
        events=[{"type": "bs_failure", "target": "BS-002", "time_s": 100, "duration_s": 10}],
    )
    run = to_run(simulate(config), 0)
    [(start, station)] = run.failure_starts()
    assert (start, station) == (100, 1)
    label = failure_label(run, 60)
    assert np.flatnonzero(label[:, 1]).tolist() == list(range(40, 100))
    assert label.sum() == 60
    part = rows(run, 1, 0)
    assert not ((part.station == 1) & (part.time >= 100) & (part.time < 110)).any()


# --- metrics ----------------------------------------------------------------------------------


def test_alarm_episodes_leads_and_false_alarms() -> None:
    alarm = np.zeros(300, dtype=bool)
    alarm[50:60] = True  # false alarm
    alarm[150:170] = True  # continues with a short gap until the failure at 200
    alarm[173:200] = True
    usable = np.ones(300, dtype=bool)
    result = ev.alarm_events(alarm, usable, [200, 280], horizon=60, interval_s=1.0)
    assert result.lead_s == [50, None]
    assert result.false_episodes == 1
    summary = ev.merge([result, result]).summary()
    assert (summary["failures"], summary["detected"], summary["median_lead_s"]) == (4, 2, 50)
    assert summary["false_alarms_per_station_hour"] == pytest.approx(2 / (600 / 3600))


def test_threshold_and_calibration_by_hand() -> None:
    label = np.array([1, 1, 0, 1, 0, 0], dtype=bool)
    score = np.array([0.9, 0.8, 0.7, 0.6, 0.2, 0.1])
    assert ev.best_threshold(label, score) == 0.6
    assert ev.calibration_error(np.array([1, 0]), np.array([0.5, 0.5])) == pytest.approx(0)
    assert ev.calibration_error(np.array([0, 0]), np.array([0.95, 0.95])) == pytest.approx(0.95)


# --- the whole chain --------------------------------------------------------------------------


def test_dataset_training_and_live_prediction(tmp_path: Path) -> None:
    folder, models = tmp_path / "data", tmp_path / "models"
    metadata = generate(make_config(duration_s=300), 14, 50, folder, jobs=2)
    split = {s: {r.seed for r in load(folder, s)} for s in ("train", "validation", "test")}
    assert sum(map(len, split.values())) == 14 == len(set.union(*split.values()))
    assert all(split.values()) and metadata["controller"] == "none"
    args = ["train", "--dataset", str(folder), "--out", str(models), "--no-deep"]
    assert main(args) == 0
    report = json.loads((models / "report.json").read_text())
    assert set(report["load"]) >= {"persistence", "gradient_boosting"}

    # Live features are the same as those built from a stored run
    config = random_scenario(make_config(duration_s=130), 3)
    engine, predictor = SimulationEngine(config), Predictor(models)
    prediction = None
    for step in range(130):
        sample = engine.step()
        assert sample is not None
        predictor.observe(sample.base_stations)
        prediction = predictor.predict(sample.base_stations)
        assert (prediction is None) == (step < WINDOW - 1)
    run = to_run(simulate(config), 3)
    offline = build_features(run.data, run.neighbours)[-1]
    live = build_features(np.stack(predictor.history), run.neighbours)[-1]
    np.testing.assert_allclose(live, offline, rtol=1e-4, atol=1e-4)
    assert prediction is not None
    on = np.isfinite(prediction.failure_probability)
    assert (
        (prediction.failure_probability[on] >= 0) & (prediction.failure_probability[on] <= 1)
    ).all()
    assert (prediction.load_upper[on] >= prediction.load[on]).all()

    settings = Settings(database=tmp_path / "t.db", models=models, refresh_hz=20)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.get("/api/models").json()["runs"]["test"] == len(split["test"])
        config = make_config(duration_s=70)
        client.post("/api/simulation/create", json={"config": config.model_dump(mode="json")})
        assert client.get("/api/predictions").json() is None
        client.put("/api/simulation/speed", json={"speed": 0})
        client.post("/api/simulation/start")
        for _ in range(400):
            if client.get("/api/simulation/status").json()["status"] == "finished":
                break
        answer = client.get("/api/predictions").json()
        assert answer["data_kind"] == "predicted" and len(answer["stations"]) == 7

    # A model file with anything unexpected in it is refused
    import skops.io

    skops.io.dump(np.random.default_rng, models / "failure.skops")
    with pytest.raises(ValueError, match="unexpected types"):
        Predictor(models)


def test_a_slow_model_does_not_stop_the_simulation(tmp_path: Path) -> None:
    class Slow:
        def __init__(self) -> None:
            self.settings, self.threshold = {"failure_horizon_s": 60}, 0.5
            self.free: list[bool] = []

        def reset(self) -> None: ...
        def observe(self, table: Any) -> None: ...
        def window(self) -> Any:
            return ()

        def predict_from(self, window: Any, table: Any) -> Prediction:
            # Another thread must be able to take the lock while the models work
            with ThreadPoolExecutor(1) as pool:
                got = pool.submit(service.lock.acquire, True, 1).result()
                self.free.append(got)
                if got:
                    pool.submit(service.lock.release).result()
            n = np.zeros(7)
            return Prediction(1.0, n, np.zeros((7, 3)), np.zeros((7, 3)), n)

    slow: Any = Slow()
    service = SimulationService(Database(tmp_path / "t.db"), 5, 10**6, slow)
    service.create(make_config(duration_s=30))
    service.start()
    while service.status == "running":
        time.sleep(0.01)
    first = service.predictions()
    assert first is not None and service.predictions() is first
    assert slow.free == [True]


def test_server_works_without_models(tmp_path: Path) -> None:
    settings = Settings(database=tmp_path / "t.db", models=tmp_path / "none")
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.get("/api/models").json() is None
        assert client.get("/api/predictions").json() is None


@pytest.mark.skipif(not available(), reason="PyTorch is optional")
def test_recurrent_model_learns_and_windows_end_at_the_present() -> None:
    run = to_run(simulate(make_config(duration_s=130)), 0)
    x = windows(run, np.array([80, 100]), np.array([0, 3]))
    np.testing.assert_array_equal(x[0, -1], run.data[80, 0])
    assert x.shape == (2, WINDOW // 2, len(CHANNELS))
    rng = np.random.default_rng(0)
    signal = rng.normal(size=(2000, 10, 3))
    target = (signal[:, :, 1].mean(axis=1, keepdims=True) > 0).astype(float)
    net = SequenceModel("gru", 1, classify=True).fit(
        signal[:1500], target[:1500], signal[1500:], target[1500:], epochs=8
    )
    assert ((net.predict(signal[1500:]) > 0.5) == target[1500:]).mean() > 0.9
