"""Trains and compares every model on one dataset.

Models learn from the training runs. Calibration, alarm thresholds and early stopping use the
validation runs. The test runs are used once, for the report.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    HistGradientBoostingRegressor,
    IsolationForest,
    RandomForestClassifier,
)
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import average_precision_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import OneClassSVM

from backend.compute import select
from backend.simulation.units import BoolArray, FloatArray

from . import evaluation as ev
from .datasets import Run, load
from .features import CHANNELS, FEATURES, WINDOW, build_features
from .sequence import SequenceModel, available, windows

FAILURE_HORIZON_S = 60
LOAD_HORIZONS_S = (10, 30, 60)
STRIDE = 5  # training and row metrics use every fifth sample; neighbours are nearly identical
LOAD = "resource_utilisation"
SCORE_CLIP = 1e-6


@dataclass(frozen=True)
class Rows:
    """Samples of one run: time index, station and features."""

    run: Run
    time: np.ndarray
    station: np.ndarray
    x: FloatArray


def rows(run: Run, stride: int, tail: int) -> Rows:
    """Active stations at every `stride`-th time that has a full past and `tail` samples ahead."""
    features = build_features(run.data, run.neighbours)
    times = np.arange(WINDOW - 1, len(run.time_s) - tail, stride)
    keep = run.active[times]
    t, s = np.nonzero(keep)
    return Rows(run, times[t], s, features[times[t] - WINDOW + 1, s])


def failure_label(run: Run, horizon: int) -> BoolArray:
    """(time, station): the station works now and fails within the next `horizon` samples."""
    label = np.zeros_like(run.failed)
    for start, station in run.failure_starts():
        label[max(start - horizon, 0) : start, station] = True
    return label & ~run.failed


def _stack(parts: Sequence[Rows]) -> FloatArray:
    return np.concatenate([p.x for p in parts])


def _sequences(parts: Sequence[Rows]) -> FloatArray:
    return np.concatenate([windows(p.run, p.time, p.station) for p in parts])


def _split(values: np.ndarray, parts: Sequence[Rows]) -> Iterator[np.ndarray]:
    end = 0
    for part in parts:
        yield values[end : end + len(part.time)]
        end += len(part.time)


def _column(name: str) -> int:
    return FEATURES.index(name)


# --- failure prediction -----------------------------------------------------------------------


def _failure_models(seed: int) -> dict[str, Any]:
    return {
        "logistic_regression": make_pipeline(
            StandardScaler(), LogisticRegression(alpha=10.0, max_iter=2000)
        ),
        "random_forest": RandomForestClassifier(
            300, min_samples_leaf=20, max_features="sqrt", n_jobs=-1, random_state=seed
        ),
        # Chosen among six settings by precision-recall on the validation runs
        "gradient_boosting": HistGradientBoostingClassifier(
            learning_rate=0.05, max_iter=100, max_leaf_nodes=8, min_samples_leaf=500,
            l2_regularization=30.0, max_features=0.3, early_stopping=False, random_state=seed,
        ),
    }  # fmt: skip


def _probability(model: Any, _: Sequence[Rows], x: FloatArray) -> FloatArray:
    return np.asarray(model.predict_proba(x)[:, 1])


def _sequence_probability(net: SequenceModel, parts: Sequence[Rows], _: FloatArray) -> FloatArray:
    return net.predict(_sequences(parts))[:, 0]


def train_failure(
    data: dict[str, list[Run]], seed: int, device: str | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Returns the report and the deployable gradient boosting model with its calibration."""
    horizon = FAILURE_HORIZON_S
    # The end of a run is left out: whether a station fails after it is unknown
    part = {k: [rows(r, STRIDE, horizon) for r in v] for k, v in data.items()}
    y = {
        k: np.concatenate([failure_label(p.run, horizon)[p.time, p.station] for p in v])
        for k, v in part.items()
    }
    x = {k: _stack(v) for k, v in part.items()}
    dense = [rows(r, 1, 0) for r in data["test"]]  # every sample, for alarms and lead times

    scorers: dict[str, Callable[[Sequence[Rows], FloatArray], FloatArray]] = {}
    health = _column("health_reading.mean10")
    scorers["health_threshold"] = lambda _, f: 1 - f[:, health]
    fitted: dict[str, Any] = {}
    for name, model in _failure_models(seed).items():
        fitted[name] = model.fit(x["train"], y["train"])
        scorers[name] = partial(_probability, fitted[name])
    if device:  # None: without the recurrent models
        for cell in ("gru", "lstm"):
            net = SequenceModel(cell, 1, classify=True, seed=seed, device=device).fit(
                _sequences(part["train"]), y["train"][:, None],
                _sequences(part["validation"]), y["validation"][:, None],
            )  # fmt: skip
            scorers[cell] = partial(_sequence_probability, net)

    report: dict[str, Any] = {}
    deployed: dict[str, Any] = {}
    for name, scorer in scorers.items():
        score = {k: scorer(part[k], x[k]) for k in ("validation", "test")}
        calibration = IsotonicRegression(y_min=0, y_max=1, out_of_bounds="clip").fit(
            score["validation"], y["validation"]
        )
        threshold = ev.best_threshold(y["validation"], score["validation"])
        result: dict[str, Any] = ev.classification(y["test"], score["test"], threshold)
        groups = list(zip(_split(y["test"], part["test"]), _split(score["test"], part["test"]),
                          strict=True))  # fmt: skip
        result["pr_auc_interval"] = ev.bootstrap_interval(groups, _pooled_precision)
        result["calibrated"] = ev.probability_quality(y["test"], calibration.predict(score["test"]))
        if name != "health_threshold":
            result["uncalibrated"] = ev.probability_quality(y["test"], score["test"])
        start = time.perf_counter()
        alarms = scorer(dense, _stack(dense)) >= threshold
        result["inference_us_per_station"] = (time.perf_counter() - start) / len(alarms) * 1e6
        result["events"] = _failure_events(dense, alarms, horizon)
        report[name] = result
        if name == "gradient_boosting":
            deployed = {
                "model": fitted[name],
                "threshold": float(calibration.predict([threshold])[0]),
                "calibration_x": calibration.X_thresholds_,
                "calibration_y": calibration.y_thresholds_,
            }
    return report, deployed


def _pooled_precision(groups: list[tuple[FloatArray, FloatArray]]) -> float:
    label = np.concatenate([g[0] for g in groups])
    if not label.any():
        return float("nan")
    return float(average_precision_score(label, np.concatenate([g[1] for g in groups])))


def _failure_events(parts: Sequence[Rows], alarms: BoolArray, horizon: int) -> dict[str, Any]:
    results: dict[str, list[ev.EventResult]] = {"all": [], "with_warning": [], "sudden": []}
    for part, on in zip(parts, _split(alarms, parts), strict=True):
        run = part.run
        interval = float(run.time_s[1] - run.time_s[0])
        grid = np.zeros_like(run.failed)
        grid[part.time[on], part.station[on]] = True
        starts = [(t, s) for t, s in run.failure_starts() if t >= WINDOW]
        for station in range(run.failed.shape[1]):
            usable = run.active[:, station].copy()
            usable[: WINDOW - 1] = False
            mine = [t for t, s in starts if s == station]
            # True health just before the failure tells whether there was anything to notice
            worn = [t for t in mine if run.health[t - 1, station] < 0.999]
            for key, chosen in (("all", mine), ("with_warning", worn),
                                ("sudden", sorted(set(mine) - set(worn)))):  # fmt: skip
                results[key].append(
                    ev.alarm_events(grid[:, station], usable, chosen, horizon, interval)
                )
    out = {k: ev.merge(v).summary() for k, v in results.items()}
    for key in ("with_warning", "sudden"):  # false alarms only make sense against all failures
        out[key].pop("false_alarms_per_station_hour")
    return out


# --- congestion forecasting -------------------------------------------------------------------


def train_load(
    data: dict[str, list[Run]], seed: int, device: str | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Radio load 10, 30 and 60 s ahead, for stations that are still active then."""
    longest = max(LOAD_HORIZONS_S)
    part = {k: [rows(r, STRIDE, longest) for r in v] for k, v in data.items()}
    x = {k: _stack(v) for k, v in part.items()}
    now, short = _column(f"{LOAD}.now"), _column(f"{LOAD}.mean10")
    long_, slope = _column(f"{LOAD}.mean60"), _column(f"{LOAD}.slope30")
    channel = list(CHANNELS).index(LOAD)

    def target(p: Rows, h: int) -> FloatArray:
        load = p.run.data[p.time + h, p.station, channel]
        return np.where(p.run.active[p.time + h, p.station], load, np.nan)

    def smoothed(parts: Sequence[Rows], alpha: float = 0.2) -> FloatArray:
        weight = alpha * (1 - alpha) ** np.arange(WINDOW)[::-1]
        weight /= weight.sum()
        past = [
            p.run.data[p.time[:, None] + np.arange(-WINDOW + 1, 1), p.station[:, None], channel]
            for p in parts
        ]
        return np.asarray(np.concatenate(past) @ weight)

    y = {k: np.stack([np.concatenate([target(p, h) for p in v]) for h in LOAD_HORIZONS_S], axis=1)
         for k, v in part.items()}  # fmt: skip
    predictions: dict[str, FloatArray] = {}
    test, width = x["test"], len(LOAD_HORIZONS_S)
    ahead = np.array(LOAD_HORIZONS_S)
    predictions["persistence"] = np.repeat(test[:, [now]], width, axis=1)
    predictions["moving_average_10s"] = np.repeat(test[:, [short]], width, axis=1)
    predictions["moving_average_60s"] = np.repeat(test[:, [long_]], width, axis=1)
    predictions["exponential_smoothing"] = np.repeat(smoothed(part["test"])[:, None], width, axis=1)
    predictions["linear_trend"] = np.clip(test[:, [short]] + test[:, [slope]] * ahead, 0, 1)
    linear, boosted, upper = [], [], []
    for i in range(width):
        known = np.isfinite(y["train"][:, i])
        inputs, values = x["train"][known], y["train"][known, i]
        linear.append(make_pipeline(StandardScaler(), Ridge(10.0)).fit(inputs, values))
        options: dict[str, Any] = {
            "learning_rate": 0.05, "max_iter": 200, "max_leaf_nodes": 15, "min_samples_leaf": 50,
            "early_stopping": False, "random_state": seed,
        }  # fmt: skip
        boosted.append(
            HistGradientBoostingRegressor(loss="absolute_error", **options).fit(inputs, values)
        )
        upper.append(
            HistGradientBoostingRegressor(loss="quantile", quantile=0.9, **options).fit(
                inputs, values
            )
        )
    predictions["ridge_regression"] = np.stack(
        [np.clip(m.predict(test), 0, 1) for m in linear], axis=1
    )
    predictions["gradient_boosting"] = np.stack(
        [np.clip(m.predict(test), 0, 1) for m in boosted], axis=1
    )
    if device:  # None: without the recurrent models
        whole = {k: np.isfinite(v).all(axis=1) for k, v in y.items()}
        sequence = {k: _sequences(v) for k, v in part.items()}
        for cell in ("gru", "lstm"):
            net = SequenceModel(cell, width, classify=False, seed=seed, device=device).fit(
                sequence["train"][whole["train"]], y["train"][whole["train"]],
                sequence["validation"][whole["validation"]],
                y["validation"][whole["validation"]],
            )  # fmt: skip
            predictions[cell] = np.clip(net.predict(sequence["test"]), 0, 1)

    report: dict[str, Any] = {}
    for name, values in predictions.items():
        report[name] = {}
        for i, h in enumerate(LOAD_HORIZONS_S):
            known_test = np.isfinite(y["test"][:, i])
            error = values[known_test, i] - y["test"][known_test, i]
            base = predictions["persistence"][known_test, i] - y["test"][known_test, i]
            mae = float(np.abs(error).mean())
            report[name][f"{h}s"] = {
                "mae": mae,
                "rmse": float(np.sqrt((error**2).mean())),
                "mae_reduction_vs_persistence": 1 - mae / float(np.abs(base).mean()),
            }
    ceiling = np.stack([np.clip(m.predict(test), 0, 1) for m in upper], axis=1)
    coverage = {
        f"{h}s": float(np.mean((y["test"][:, i] <= ceiling[:, i])[np.isfinite(y["test"][:, i])]))
        for i, h in enumerate(LOAD_HORIZONS_S)
    }
    report["gradient_boosting"]["share_below_90_percent_bound"] = coverage
    return report, {"models": boosted, "upper": upper}


# --- anomaly detection ------------------------------------------------------------------------

ANOMALY_FEATURES = [
    f"{c}.{s}"
    for c in ("health_reading", "temperature_c", "sinr_p50_db", "sinr_p10_db", "latency_ms",
              "packet_loss_ratio",  "backhaul_utilisation",
              "resource_utilisation", "throughput_mbps")
    for s in ("mean10", "std30")
]  # fmt: skip
FALSE_ALARM_RATE = 0.01


class ZScore:
    """Largest absolute deviation from normal, in robust standard deviations."""

    def fit(self, x: FloatArray) -> ZScore:
        self.centre = np.median(x, axis=0)
        spread = np.percentile(x, 84, axis=0) - np.percentile(x, 16, axis=0)
        self.scale = np.maximum(spread / 2, 1e-3)
        return self

    def score(self, x: FloatArray) -> FloatArray:
        return np.asarray(np.abs((x - self.centre) / self.scale).max(axis=1))


def train_anomaly(data: dict[str, list[Run]], seed: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """Learns normal operation only: no fault label is used for training, except to leave faulty
    samples out. Link capacity is not an input, since a cut link would then be trivial to spot."""
    columns = [_column(f) for f in ANOMALY_FEATURES]
    part = {k: [rows(r, STRIDE, 0) for r in v] for k, v in data.items()}
    x = {k: _stack(v)[:, columns] for k, v in part.items()}

    def flags(parts: Sequence[Rows], kind: str) -> BoolArray:
        return np.concatenate([p.run.faults()[kind][p.time, p.station] for p in parts])

    kinds = ("degradation", "backhaul", "interference")
    fault = {k: {f: flags(v, f) for f in kinds} for k, v in part.items()}
    normal = {k: ~np.any(list(v.values()), axis=0) for k, v in fault.items()}
    train = x["train"][normal["train"]]
    rng = np.random.default_rng(seed)
    few = train[rng.choice(len(train), min(4000, len(train)), replace=False)]
    forest = IsolationForest(n_estimators=200, random_state=seed, n_jobs=-1).fit(train)
    machine = make_pipeline(StandardScaler(), OneClassSVM(nu=0.01, gamma="scale")).fit(few)
    simple = ZScore().fit(train)
    scorers: dict[str, Callable[[FloatArray], FloatArray]] = {
        "z_score": simple.score,
        "isolation_forest": lambda v: -forest.score_samples(v),
        "one_class_svm": lambda v: -machine.decision_function(v),
    }
    report: dict[str, Any] = {}
    deployed: dict[str, Any] = {}
    for name, scorer in scorers.items():
        limit = float(np.quantile(scorer(x["validation"][normal["validation"]]),
                                  1 - FALSE_ALARM_RATE))  # fmt: skip
        score = scorer(x["test"])
        anomalous = ~normal["test"]
        report[name] = {
            "roc_auc": ev.classification(anomalous, score, limit)["roc_auc"],
            "pr_auc": ev.classification(anomalous, score, limit)["pr_auc"],
            "prevalence": float(anomalous.mean()),
            "false_alarm_rate": float((score[normal["test"]] > limit).mean()),
            "recall": {k: float((score[fault["test"][k]] > limit).mean()) for k in kinds},
        }
        if name == "one_class_svm":
            typical = float(np.median(scorer(x["validation"][normal["validation"]])))
            deployed = {"model": machine, "limit": limit, "typical": typical}
    return report, deployed


# --- everything -------------------------------------------------------------------------------


def _family(job: tuple[str, Path, int, str | None]) -> tuple[dict[str, Any], dict[str, Any]]:
    name, folder, seed, device = job
    data = {split: load(folder, split) for split in ("train", "validation", "test")}
    if name == "failure":
        return train_failure(data, seed, device)
    if name == "load":
        return train_load(data, seed, device)
    return train_anomaly(data, seed)


def train_all(
    folder: Path, seed: int = 0, deep: bool | None = None, device: str = "cpu"
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Returns the report and the models. `deep=None` includes the recurrent models if PyTorch is
    installed. The three families share nothing, so they are trained in parallel."""
    chosen = select(device) if (available() if deep is None else deep) else None
    names = ("failure", "load", "anomaly")
    with ProcessPoolExecutor(len(names)) as pool:
        results = list(pool.map(_family, [(n, folder, seed, chosen) for n in names]))
    splits = [e["split"] for e in json.loads((folder / "metadata.json").read_text())["runs"]]
    report = {
        "data_kind": "simulated",
        "dataset": folder.name,
        "runs": {s: splits.count(s) for s in ("train", "validation", "test")},
        "seed": seed,
        "failure_horizon_s": FAILURE_HORIZON_S,
        **{n: r[0] for n, r in zip(names, results, strict=True)},
    }
    return report, {n: r[1] for n, r in zip(names, results, strict=True)}
