"""Do the predictions stay accurate once a controller acts on the network?

The models learned from networks nobody controls. A controller changes the loads, and a failure that
it prepared for looks different. Here the saved models meet the same scenarios with and without one.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import average_precision_score
from threadpoolctl import threadpool_limits

from backend.controllers.variants import build
from backend.intelligence.datasets import random_scenario, simulate, to_run
from backend.intelligence.features import CHANNELS
from backend.intelligence.registry import DEFAULT_FOLDER, Predictor
from backend.intelligence.training import (
    FAILURE_HORIZON_S,
    LOAD,
    LOAD_HORIZONS_S,
    STRIDE,
    failure_label,
    rows,
)
from backend.simulation.config import SimulationConfig

from .compare import paired_difference

FIRST_SEED = 2000  # the models were trained and tested on 1000 to 1199


def run_one(job: tuple[SimulationConfig, str, int, Path]) -> dict[str, Any]:
    base, name, seed, folder = job
    config = random_scenario(base, seed)
    run = to_run(simulate(config, None if name == "none" else build(name, config)), seed)
    predictor = Predictor(folder)
    part = rows(run, STRIDE, max(FAILURE_HORIZON_S, *LOAD_HORIZONS_S))
    chance = np.interp(
        predictor.failure.predict_proba(part.x)[:, 1],
        predictor.settings["calibration_x"],
        predictor.settings["calibration_y"],
    )
    load = run.data[:, :, list(CHANNELS).index(LOAD)]
    error, unchanged = [], []
    for model, h in zip(predictor.load, LOAD_HORIZONS_S, strict=True):
        later = part.time + h
        known = run.active[later, part.station]
        truth = load[later, part.station][known]
        guess = np.clip(model.predict(part.x[known]), 0, 1)
        error.append(float(np.abs(guess - truth).mean()))
        unchanged.append(float(np.abs(load[part.time, part.station][known] - truth).mean()))
    return {
        "controller": name,
        "seed": seed,
        "fails": failure_label(run, FAILURE_HORIZON_S)[part.time, part.station].tolist(),
        "probability": chance.tolist(),
        "threshold": predictor.threshold,
        "load_error": error,
        "persistence_error": unchanged,
    }


def study(
    base: SimulationConfig,
    controllers: Sequence[str],
    seeds: int,
    folder: Path = DEFAULT_FOLDER,
    jobs: int = 0,
) -> dict[str, Any]:
    names = ["none", *(c for c in controllers if c != "none")]
    numbers = range(FIRST_SEED, FIRST_SEED + seeds)
    work = [(base, name, seed, folder) for name in names for seed in numbers]
    # One thread for each process; otherwise they get in each other's way
    with ProcessPoolExecutor(
        jobs or max((os.cpu_count() or 2) - 2, 1), initializer=threadpool_limits, initargs=(1,)
    ) as pool:
        results = list(pool.map(run_one, work))
    by = {(r["controller"], r["seed"]): r for r in results}
    report: dict[str, Any] = {}
    for name in names:
        mine = [by[name, s] for s in numbers]
        label = np.concatenate([r["fails"] for r in mine]).astype(bool)
        chance = np.concatenate([r["probability"] for r in mine])
        alarm = chance >= mine[0]["threshold"]
        load = {}
        for i, h in enumerate(LOAD_HORIZONS_S):
            here = [r["load_error"][i] for r in mine]
            d = paired_difference(here, [by["none", s]["load_error"][i] for s in numbers])
            load[f"{h}s"] = {
                "mae": float(np.mean(here)),
                "mae_persistence": float(np.mean([r["persistence_error"][i] for r in mine])),
                "change": [d.mean, d.low, d.high],
            }
        report[name] = {
            "failure_pr_auc": float(average_precision_score(label, chance)),
            "failure_share": float(label.mean()),
            "recall": float(alarm[label].mean()),
            "precision": float(label[alarm].mean()) if alarm.any() else None,
            "load": load,
        }
    return {"data_kind": "simulated", "seeds": [numbers[0], numbers[-1]], "controllers": report}
