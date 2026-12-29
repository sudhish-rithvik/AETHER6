"""Saved models, and live predictions from them.

Models are stored with skops, which refuses to load anything but known, harmless types. Python
pickles are never read.
"""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import skops.io

from backend.simulation.recorder import git_commit
from backend.simulation.telemetry import Table
from backend.simulation.units import FloatArray

from .features import FEATURES, WINDOW, build_features, channel_array, neighbour_index
from .training import ANOMALY_FEATURES, FAILURE_HORIZON_S, LOAD_HORIZONS_S

DEFAULT_FOLDER = Path(__file__).resolve().parents[2] / "models/default"
# The one type of scikit-learn's own that skops leaves for us to approve
TRUSTED = {"sklearn.ensemble._hist_gradient_boosting.predictor.TreePredictor"}


def save(models: dict[str, Any], report: dict[str, Any], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    objects = {"failure": models["failure"]["model"], "anomaly": models["anomaly"]["model"]}
    for i, h in enumerate(LOAD_HORIZONS_S):
        objects[f"load_{h}s"] = models["load"]["models"][i]
        objects[f"load_{h}s_upper"] = models["load"]["upper"][i]
    for name, model in objects.items():
        skops.io.dump(model, folder / f"{name}.skops")
    settings = {
        "features": FEATURES,
        "failure_horizon_s": FAILURE_HORIZON_S,
        "failure_threshold": models["failure"]["threshold"],
        "calibration_x": list(map(float, models["failure"]["calibration_x"])),
        "calibration_y": list(map(float, models["failure"]["calibration_y"])),
        "anomaly_limit": models["anomaly"]["limit"],
        "anomaly_typical": models["anomaly"]["typical"],
        "git_commit": git_commit(),
        "dataset": report["dataset"],
    }
    (folder / "settings.json").write_text(json.dumps(settings, indent=1), encoding="utf-8")
    (folder / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


@dataclass(frozen=True)
class Prediction:
    """One entry per station; NaN where nothing can be predicted (station not active)."""

    time_s: float
    failure_probability: FloatArray  # within failure_horizon_s, calibrated
    load: FloatArray  # (station, horizon)
    load_upper: FloatArray  # 90 % upper bound
    anomaly: FloatArray  # 0: typical; above 1: more unusual than 99 % of normal operation


class Predictor:
    """Turns the latest telemetry into predictions, with the same features as in training."""

    def __init__(self, folder: Path = DEFAULT_FOLDER) -> None:
        settings_path = folder / "settings.json"
        if not settings_path.exists():
            raise FileNotFoundError(f"no trained models in {folder}: run `make models` first")
        self.settings = json.loads(settings_path.read_text(encoding="utf-8"))
        if self.settings["features"] != FEATURES:
            raise ValueError(f"the models in {folder} were made by another version: train again")
        self.failure = _load(folder / "failure.skops")
        self.anomaly = _load(folder / "anomaly.skops")
        self.load = [_load(folder / f"load_{h}s.skops") for h in LOAD_HORIZONS_S]
        self.upper = [_load(folder / f"load_{h}s_upper.skops") for h in LOAD_HORIZONS_S]
        self.threshold: float = self.settings["failure_threshold"]
        self._anomaly_columns = [FEATURES.index(f) for f in ANOMALY_FEATURES]
        self.reset()

    def reset(self) -> None:
        """Forget the past, before a new run."""
        self.history: deque[FloatArray] = deque(maxlen=WINDOW)
        self.neighbours: np.ndarray | None = None

    def observe(self, table: Table) -> None:
        self.history.append(channel_array([table])[0])
        if self.neighbours is None:
            self.neighbours = neighbour_index(np.column_stack([table["x_m"], table["y_m"]]))

    def window(self) -> tuple[FloatArray, np.ndarray] | None:
        """A copy of the recent past; None until a full window has been observed."""
        if len(self.history) < WINDOW or self.neighbours is None:
            return None
        return np.stack(self.history), self.neighbours

    def predict(self, table: Table) -> Prediction | None:
        """For the last observed sample."""
        window = self.window()
        return None if window is None else self.predict_from(window, table)

    def predict_from(self, window: tuple[FloatArray, np.ndarray], table: Table) -> Prediction:
        """`table` is the last sample of `window`. Reads nothing that observe() changes."""
        x = build_features(*window)[-1]
        on = np.array([s == "active" for s in table["state"]])
        n, width = len(on), len(LOAD_HORIZONS_S)
        failure, anomaly = np.full(n, np.nan), np.full(n, np.nan)
        load, upper = np.full((n, width), np.nan), np.full((n, width), np.nan)
        if on.any():
            rows = x[on]
            failure[on] = np.interp(
                self.failure.predict_proba(rows)[:, 1],
                self.settings["calibration_x"],
                self.settings["calibration_y"],
            )
            score = -self.anomaly.decision_function(rows[:, self._anomaly_columns])
            low, limit = self.settings["anomaly_typical"], self.settings["anomaly_limit"]
            anomaly[on] = (score - low) / (limit - low)
            for i in range(width):
                load[on, i] = np.clip(self.load[i].predict(rows), 0, 1)
                upper[on, i] = np.clip(self.upper[i].predict(rows), load[on, i], 1)
        return Prediction(float(table["timestamp_s"][0]), failure, load, upper, anomaly)


def _load(path: Path) -> Any:
    unknown = set(skops.io.get_untrusted_types(file=path)) - TRUSTED
    if unknown:
        raise ValueError(f"{path} contains unexpected types: {', '.join(sorted(unknown))}")
    return skops.io.load(path, trusted=sorted(TRUSTED))
