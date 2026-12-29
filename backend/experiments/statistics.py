"""Statistics of an experiment. Runs are paired: same scenario, same seed, other controller."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from scipy import stats

from .compare import paired_difference

Row = dict[str, Any]


def _judged(row: Row, verdict: str) -> int:
    return int(row["decisions"].get(f"judged: {verdict}", 0))


def _recovery(row: Row) -> float | None:
    """Mean time to recover from the disruptions of the run; without any, nothing to report.
    A disruption that lasted until its repair counts with its whole length."""
    times = [
        r["end_s"] - r["start_s"] if r["recovery_s"] is None else r["recovery_s"]
        for r in row["recoveries"]
    ]
    return float(np.mean(times)) if times else None


def _success(row: Row) -> float | None:
    good, bad = _judged(row, "confirmed"), _judged(row, "no clear effect")
    undone = _judged(row, "rolled back")
    return 100 * good / (good + bad + undone) if good + bad + undone else None


def _metric(name: str, factor: float = 1.0) -> Callable[[Row], float | None]:
    def get(row: Row) -> float | None:
        value = row["metrics"][name]
        return None if value is None else factor * float(value)

    return get


def _safety(name: str, factor: float = 100.0) -> Callable[[Row], float | None]:
    return lambda row: factor * float(row["safety"][name])


# name: (label, unit, +1 if more is better or -1, how to read it from a run)
METRICS: dict[str, tuple[str, str, int, Callable[[Row], float | None]]] = {
    "quality": ("Quality target met", "%", 1, _metric("qos_satisfied_ratio", 100)),
    "critical": ("Critical devices served", "%", 1, _metric("critical_availability", 100)),
    "availability": ("Devices served", "%", 1, _metric("availability", 100)),
    "loss": ("Data lost", "%", -1, _metric("packet_loss_ratio", 100)),
    "latency": ("Mean latency", "ms", -1, _metric("latency_mean_ms")),
    "latency_p95": ("95th percentile latency", "ms", -1, _metric("latency_p95_ms")),
    "throughput": ("Throughput", "Mbit/s", 1, _metric("throughput_mbps")),
    "power": ("Mean power", "W", -1, _metric("mean_power_w")),
    "efficiency": ("Energy efficiency", "kbit/J", 1, _metric("energy_efficiency_kbit_per_j")),
    "recovery": ("Recovery time", "s", -1, _recovery),
    "trips": ("Overload shutdowns", "per run", -1, _metric("overload_trips")),
    "critical_violation": (
        "Time with under 99 % of critical devices served", "%", -1,
        _safety("critical_below_99_percent"),
    ),
    "saturated": ("Time with a saturated station", "%", -1, _safety("station_saturated")),
    "disconnected": (
        "Most devices disconnected at once", "devices", -1,
        _safety("most_disconnected_devices", 1.0),
    ),
    "commands": ("Commands given", "per run", -1, lambda r: float(r["actions"])),
    "success": ("Judged actions that kept their promise", "%", 1, _success),
    "rolled_back": ("Actions undone", "per run", -1, lambda r: float(_judged(r, "rolled back"))),
    "thinking": ("Longest decision", "ms", -1, lambda r: float(r["computing"]["longest_ms"])),
}  # fmt: skip


def holm(p: Sequence[float]) -> list[float]:
    """Adjusted p-values for several tests at once (Holm 1979)."""
    order = [int(k) for k in np.argsort(p, kind="stable")]
    out, highest = [0.0] * len(p), 0.0
    for rank, k in enumerate(order):
        highest = max(highest, min(1.0, (len(p) - rank) * p[k]))
        out[k] = highest
    return out


def _p_value(delta: np.ndarray) -> float:
    if len(delta) < 2 or np.allclose(delta, 0):
        return 1.0
    if np.allclose(delta, delta[0]):
        return 0.0
    return float(stats.ttest_1samp(delta, 0.0).pvalue)


def analyse(
    rows: Sequence[Row], proposed: str, controllers: Sequence[str] | None = None
) -> dict[str, Any]:
    """Per case and metric: each controller's mean and spread, and proposed minus the others.

    Only seeds that every controller has finished count. Within a metric, the p-values of all
    cases and opponents are adjusted together.
    """
    cases = list(dict.fromkeys(r["case"] for r in rows))
    # In an unfinished experiment some controllers may not have any run yet
    controllers = list(controllers or dict.fromkeys(r["controller"] for r in rows))
    index = {(r["case"], r["controller"], r["seed"]): r for r in rows}
    result: dict[str, Any] = {"proposed": proposed, "controllers": controllers, "cases": {}}
    for case in cases:
        seeds = sorted({r["seed"] for r in rows if r["case"] == case})
        full = [s for s in seeds if all((case, c, s) in index for c in controllers)]
        result["cases"][case] = {"seeds": full, "metrics": {}}
    for key, (_, _, _, read) in METRICS.items():
        tests: list[tuple[dict[str, Any], float]] = []
        for case in cases:
            seeds = result["cases"][case]["seeds"]
            values = {c: [read(index[case, c, s]) for s in seeds] for c in controllers}
            entry: dict[str, Any] = {"controllers": {}, "proposed_minus": {}}
            for c, v in values.items():
                known = np.array([x for x in v if x is not None], dtype=float)
                if len(known):
                    entry["controllers"][c] = {
                        "mean": float(known.mean()),
                        "sd": float(known.std(ddof=1)) if len(known) > 1 else None,
                        "n": len(known),
                    }
            for c in controllers:
                both = [
                    (a, b) for a, b in zip(values[proposed], values[c], strict=True)
                    if a is not None and b is not None
                ]  # fmt: skip
                if c == proposed or len(both) < 2:
                    continue
                a, b = np.array(both).T
                d = paired_difference(a, b)
                item = {"mean": d.mean, "low": d.low, "high": d.high, "n": d.seeds}
                entry["proposed_minus"][c] = item
                tests.append((item, _p_value(a - b)))
            result["cases"][case]["metrics"][key] = entry
        for (item, p), adjusted in zip(tests, holm([p for _, p in tests]), strict=True):
            item["p"], item["p_adjusted"] = p, adjusted
    return result
