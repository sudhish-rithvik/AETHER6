"""The study of how far the twin should look ahead."""

import numpy as np

from backend.experiments.horizon import HORIZONS_S, analyse, run_one
from backend.tests.conftest import make_config


def test_losses_are_measured_against_the_best_option() -> None:
    config = make_config(duration_s=110, traffic={"scale": 1.8})
    rows = run_one(("busy", config, config))
    assert [r["time_s"] for r in rows] == [45]  # at 85 s the end is too near to judge
    for losses in rows[0]["loss"].values():
        assert set(losses) == {str(h) for h in HORIZONS_S}
        assert min(losses.values()) >= 0


def made_up(depends_on_load: bool) -> list[dict]:
    rng, rows = np.random.default_rng(1), []
    for seed in range(8):
        for _ in range(30):
            busy = bool(rng.random() < 0.5)
            best = 1 if busy and depends_on_load else 3
            loss = {str(h): abs(i - best) + rng.random() for i, h in enumerate(HORIZONS_S)}
            rows.append({"seed": seed, "load": 0.9 if busy else 0.3, "load_change": 0.0,
                         "health": 1.0, "twin_error": 0.0, "loss": {"20": loss}})  # fmt: skip
    return rows


def test_adapting_helps_only_if_the_best_horizon_depends_on_the_situation() -> None:
    found = analyse(made_up(True), 20)["situations"]["network is busy"]
    assert (found["horizon_if_so_s"], found["horizon_otherwise_s"]) == (10, 40)
    assert found["high"] < -0.5
    same = analyse(made_up(False), 20)["situations"]["network is busy"]
    assert same["horizon_if_so_s"] == same["horizon_otherwise_s"] and same["change_of_loss"] == 0
