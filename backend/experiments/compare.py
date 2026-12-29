"""Runs several controllers on the same seeds and compares them pair by pair."""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from scipy import stats

from backend.controllers.base import ControlLoop
from backend.controllers.variants import build
from backend.simulation.config import SimulationConfig
from backend.simulation.engine import SimulationEngine

from .recovery import analyse

METRICS = (
    "availability",
    "critical_availability",
    "qos_satisfied_ratio",
    "packet_loss_ratio",
    "throughput_mbps",
    "latency_mean_ms",
    "mean_power_w",
    "energy_efficiency_kbit_per_j",
    "overload_trips",
)


@dataclass(frozen=True)
class Difference:
    """Mean of (controller - reference) over seeds, with a 95 % t confidence interval."""

    mean: float
    low: float
    high: float
    seeds: int


def run_one(config: SimulationConfig, controller: str) -> dict[str, Any]:
    loop = ControlLoop(SimulationEngine(config), build(controller, config))
    engine = loop.engine
    time_s: list[float] = []
    quality: list[float] = []
    while not engine.finished:
        sample = loop.step()
        if sample is not None:
            time_s.append(sample.time_s)
            quality.append(sample.network["qos_satisfied_ratio"][0])
    recoveries = analyse(time_s, quality, engine.log, loop.incidents)
    decisions: Counter[str] = Counter()
    for d in getattr(loop.controller, "decisions", []):
        decisions[d.status] += 1
        if d.verification:
            decisions[f"judged: {d.verification.verdict}"] += 1
    return {
        "controller": controller,
        "seed": config.seed,
        "metrics": engine.metrics.summary(),
        "recoveries": [asdict(r) for r in recoveries],
        "incidents": len(loop.incidents),
        "actions": len(loop.actions),
        "decisions": decisions,
        "refused_actions": sum(a.outcome != "applied" for a in loop.actions),
    }


def _job(job: tuple[SimulationConfig, str]) -> dict[str, Any]:
    return run_one(*job)


def paired_difference(values: Sequence[float], reference: Sequence[float]) -> Difference:
    delta = np.asarray(values, dtype=float) - np.asarray(reference, dtype=float)
    n, mean = len(delta), float(delta.mean())
    if n < 2:
        return Difference(mean, float("nan"), float("nan"), n)
    half = float(stats.t.ppf(0.975, n - 1) * delta.std(ddof=1) / np.sqrt(n))
    return Difference(mean, mean - half, mean + half, n)


def compare(
    config: SimulationConfig, controllers: Sequence[str], seeds: Sequence[int], jobs: int = 0
) -> dict[str, Any]:
    """The first controller is the reference. Results do not depend on `jobs`."""
    work = [(config.model_copy(update={"seed": s}), c) for c in controllers for s in seeds]
    workers = min(jobs or max((os.cpu_count() or 2) - 2, 1), len(work))
    if workers == 1:
        runs = [_job(w) for w in work]
    else:
        with ProcessPoolExecutor(workers) as pool:
            runs = list(pool.map(_job, work))
    by_controller = {c: [r for r in runs if r["controller"] == c] for c in controllers}
    table: dict[str, Any] = {}
    for name, group in by_controller.items():
        table[name] = {}
        for metric in METRICS:
            values = [r["metrics"][metric] for r in group]
            if any(v is None for v in values):
                continue
            entry: dict[str, Any] = {"mean": float(np.mean(values))}
            if name != controllers[0]:
                reference = [r["metrics"][metric] for r in by_controller[controllers[0]]]
                entry["difference"] = asdict(paired_difference(values, reference))
            table[name][metric] = entry
    return {
        "data_kind": "simulated",
        "scenario": config.name,
        "config_sha256": config.digest(),
        "reference": controllers[0],
        "seeds": list(seeds),
        "comparison": table,
        "runs": runs,
    }
