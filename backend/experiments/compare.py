"""Runs several controllers on the same seeds and compares them pair by pair."""

from __future__ import annotations

import os
import time
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from scipy import stats

from backend.controllers.base import ControlLoop, observation
from backend.controllers.variants import build
from backend.simulation.config import SimulationConfig
from backend.simulation.engine import SimulationEngine
from backend.simulation.telemetry import Table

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
    seen: list[Table] = []
    busiest: list[float] = []
    thinking: list[float] = []
    while not engine.finished:
        sample = engine.step()
        if sample is not None:
            if loop.controller is not None:
                began = time.perf_counter()
                actions = loop.controller.decide(observation(sample))
                thinking.append(time.perf_counter() - began)
                loop.perform(actions)
            seen.append(sample.network)
            busiest.append(float(sample.base_stations["resource_utilisation"].max()))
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
        "safety": _safety(seen, busiest, config.warmup_s),
        "timeline": _timeline(seen),
        "computing": _computing(thinking),
        "refused_actions": sum(a.outcome != "applied" for a in loop.actions),
    }


def _safety(seen: list[Table], busiest: list[float], warmup_s: float) -> dict[str, float]:
    """Shares of time in which a limit was broken, whatever the cause."""
    counted = [k for k, n in enumerate(seen) if n["timestamp_s"][0] > warmup_s]
    critical = np.array([seen[k]["critical_availability"][0] for k in counted], dtype=float)
    everyone = np.array([seen[k]["availability"][0] for k in counted], dtype=float)
    devices = np.array([seen[k]["connected_devices"][0] for k in counted], dtype=float)
    return {
        "critical_below_99_percent": float(np.mean(critical < 0.99)),
        "availability_below_95_percent": float(np.mean(everyone < 0.95)),
        "station_saturated": float(np.mean(np.array([busiest[k] for k in counted]) >= 0.98)),
        "most_disconnected_devices": float(devices.max() - devices.min()),
    }


def _timeline(seen: list[Table], every: int = 10) -> dict[str, list[float | None]]:
    """Means over 10 samples, for figures."""
    names = ("qos_satisfied_ratio", "critical_availability", "packet_loss_ratio", "power_w",
             "sleeping_base_stations", "failed_base_stations")  # fmt: skip
    out: dict[str, list[float | None]] = {}
    for name in ("timestamp_s", *names):
        values = np.array([n[name][0] for n in seen], dtype=float)
        parts = [values[k : k + every] for k in range(0, len(values), every)]
        means = [float(p[-1] if name == "timestamp_s" else p.mean()) for p in parts]
        out[name] = [round(m, 6) if np.isfinite(m) else None for m in means]
    return out


def _computing(thinking: list[float]) -> dict[str, float]:
    """Time spent in the controller. Depends on the machine and on what else it was doing."""
    if not thinking:
        return {"total_s": 0.0, "mean_ms": 0.0, "longest_ms": 0.0}
    return {
        "total_s": sum(thinking),
        "mean_ms": 1000 * float(np.mean(thinking)),
        "longest_ms": 1000 * max(thinking),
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
