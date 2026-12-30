"""Predictions while a controller acts."""

import pytest

from backend.controllers.variants import build
from backend.experiments.shift import study
from backend.intelligence.datasets import simulate
from backend.intelligence.registry import DEFAULT_FOLDER
from backend.tests.conftest import make_config

needs_models = pytest.mark.skipif(
    not (DEFAULT_FOLDER / "settings.json").exists(), reason="no trained models"
)


def test_the_controller_really_acts() -> None:
    down = {"type": "bs_failure", "target": "BS-002", "time_s": 20, "duration_s": 60}
    config = make_config(duration_s=90, events=[down], traffic={"scale": 1.5})
    plain, controlled = simulate(config), simulate(config, build("reactive", config))
    assert plain["label_failed"] == controlled["label_failed"]  # the fault itself is the same
    assert plain["resource_utilisation"] != controlled["resource_utilisation"]


@needs_models
def test_study_compares_the_same_scenarios() -> None:
    report = study(make_config(duration_s=300), ["reactive"], 2, jobs=2)["controllers"]
    assert list(report) == ["none", "reactive"]
    assert report["none"]["load"]["30s"]["change"][0] == 0
    assert 0 < report["reactive"]["load"]["30s"]["mae"] < 1
