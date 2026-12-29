"""Metrics for imbalanced, event-like prediction problems."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

from backend.simulation.units import BoolArray, FloatArray

EPISODE_GAP = 5  # alarms at most this many samples apart belong together


def best_threshold(label: BoolArray, score: FloatArray) -> float:
    """The score threshold with the highest F1. Use on validation data only."""
    order = np.argsort(-score, kind="stable")
    hits = np.cumsum(label[order])
    f1 = 2 * hits / (np.arange(1, len(score) + 1) + label.sum())
    last_of_ties = np.append(score[order][1:] != score[order][:-1], True)
    return float(score[order][int(np.argmax(np.where(last_of_ties, f1, -1)))])


def calibration_error(label: BoolArray, probability: FloatArray, bins: int = 10) -> float:
    """Expected calibration error over equal-width bins."""
    index = np.minimum((probability * bins).astype(int), bins - 1)
    count = np.bincount(index, minlength=bins)
    gap = np.abs(
        np.bincount(index, probability, minlength=bins) - np.bincount(index, label, minlength=bins)
    )
    return float(gap.sum() / count.sum())


def classification(label: BoolArray, score: FloatArray, threshold: float) -> dict[str, float]:
    alarm = score >= threshold
    hits = float((alarm & label).sum())
    precision = hits / max(float(alarm.sum()), 1)
    recall = hits / max(float(label.sum()), 1)
    return {
        "prevalence": float(label.mean()),
        "pr_auc": float(average_precision_score(label, score)),
        "roc_auc": float(roc_auc_score(label, score)),
        "precision": precision,
        "recall": recall,
        "f1": 2 * precision * recall / max(precision + recall, 1e-12),
    }


def probability_quality(label: BoolArray, probability: FloatArray) -> dict[str, float]:
    return {
        "brier": float(brier_score_loss(label, probability)),
        "calibration_error": calibration_error(label, probability),
    }


def bootstrap_interval(
    groups: Sequence[Any], statistic: Callable[[list[Any]], float], repeats: int = 200
) -> tuple[float, float]:
    """95 % percentile interval from resampling whole runs, since rows of a run are not
    independent."""
    rng = np.random.default_rng(0)
    values = [
        statistic([groups[i] for i in rng.integers(0, len(groups), len(groups)).tolist()])
        for _ in range(repeats)
    ]
    low, high = np.nanpercentile(values, [2.5, 97.5])
    return float(low), float(high)


@dataclass(frozen=True)
class EventResult:
    lead_s: list[float | None]  # per real failure; None: no alarm in time
    false_episodes: int
    station_hours: float

    def summary(self) -> dict[str, float | int | None]:
        found = [x for x in self.lead_s if x is not None]
        return {
            "failures": len(self.lead_s),
            "detected": len(found),
            "median_lead_s": float(np.median(found)) if found else None,
            "false_alarms_per_station_hour": self.false_episodes / max(self.station_hours, 1e-9),
        }


def alarm_events(
    alarm: BoolArray, usable: BoolArray, failures: Sequence[int], horizon: int, interval_s: float
) -> EventResult:
    """Alarms of one station over one run, merged into episodes and matched to failures.

    A failure counts as detected if an episode is still going on during its last `horizon` samples.
    The lead time runs from the start of that episode. An episode that no failure follows within
    `horizon` samples of its end is a false alarm.
    """
    on = np.flatnonzero(alarm & usable)
    breaks = np.flatnonzero(np.diff(on) > EPISODE_GAP) + 1
    episodes = [(int(e[0]), int(e[-1])) for e in np.split(on, breaks) if len(e)]
    lead: list[float | None] = []
    matched: set[tuple[int, int]] = set()
    for failure in failures:
        near = [e for e in episodes if e[0] < failure and failure - horizon <= e[1] < failure]
        matched.update(near)
        lead.append(max((failure - e[0]) * interval_s for e in near) if near else None)
    hours = float(usable.sum()) * interval_s / 3600
    return EventResult(lead, len(set(episodes) - matched), hours)


def merge(results: Sequence[EventResult]) -> EventResult:
    return EventResult(
        [x for r in results for x in r.lead_s],
        sum(r.false_episodes for r in results),
        sum(r.station_hours for r in results),
    )
