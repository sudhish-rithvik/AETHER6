"""Turns a finished experiment into tables, figures and a report."""

from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path
from typing import Any

import numpy as np

from .benchmark import read_runs
from .statistics import METRICS, analyse

LABELS = {
    "none": "A: no control", "reactive": "B: fixed rules", "predictive": "C: predictive rules",
    "energy": "D: energy only", "no-uncertainty": "E: twin, no uncertainty",
    "unified": "Twin, no energy saving", "aether6": "Aether6",
    "no-prediction": "without prediction", "no-verification": "without verification",
    "no-loss": "without data loss in the score",
    "margin-70": "70 % load limit only", "margin-50": "50 % margin", "margin-35": "35 % margin",
    "margin-25": "25 % margin", "margin-15": "15 % margin",
    "placeholder": "Placeholder (untrained)", "dqn": "DQN", "ppo": "PPO",
}  # fmt: skip
MAIN = ("quality", "critical", "loss", "latency", "power", "recovery", "critical_violation",
        "trips", "commands")  # fmt: skip


def load(folder: Path) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    manifest = json.loads((folder / "plan.json").read_text("utf-8"))
    rows = read_runs(folder)
    if not rows:
        raise ValueError(f"{folder} has no finished runs yet")
    return (
        manifest,
        rows,
        analyse(rows, manifest["plan"]["proposed"], manifest["plan"]["controllers"]),
    )


def write(folder: Path, figures: bool = True) -> list[Path]:
    """Writes runs.csv, summary.csv, results.json, report.md and figures into the folder."""
    manifest, rows, result = load(folder)
    (folder / "results.json").write_text(
        json.dumps({k: manifest[k] for k in manifest if k != "plan"} | result, indent=1), "utf-8"
    )
    _runs_csv(folder / "runs.csv", rows)
    _summary_csv(folder / "summary.csv", result)
    drawn: list[Path] = []
    if figures and importlib.util.find_spec("matplotlib"):
        from .figures import draw

        random = {c["name"] for c in manifest["plan"]["cases"] if c["conditions"] == "random"}
        drawn = draw(folder, rows, result, random)
    (folder / "report.md").write_text(_markdown(manifest, result, drawn), "utf-8")
    return [folder / n for n in ("results.json", "runs.csv", "summary.csv", "report.md")] + drawn


def _runs_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as file:
        out = csv.writer(file)
        out.writerow(["id", "case", "controller", "seed", "config_sha256", *METRICS])
        for r in rows:
            values = [read(r) for _, _, _, read in METRICS.values()]
            out.writerow([r["id"], r["case"], r["controller"], r["seed"], r["config_sha256"],
                          *values])  # fmt: skip


def _summary_csv(path: Path, result: dict[str, Any]) -> None:
    proposed = result["proposed"]
    with path.open("w", newline="", encoding="utf-8") as file:
        out = csv.writer(file)
        out.writerow(["case", "metric", "unit", "controller", "n", "mean", "sd",
                      f"{proposed}_minus_this", "ci95_low", "ci95_high", "p_holm"])  # fmt: skip
        for case, data in result["cases"].items():
            for key, entry in data["metrics"].items():
                for c, v in entry["controllers"].items():
                    d = entry["proposed_minus"].get(c, {})
                    delta = [d.get(k) for k in ("mean", "low", "high", "p_adjusted")]
                    row = [case, key, METRICS[key][1], c, v["n"], v["mean"], v["sd"]]
                    out.writerow(row + delta)


def digits(key: str) -> int:
    return 0 if key in ("power", "latency", "latency_p95", "thinking", "commands") else 2


def _markdown(manifest: dict[str, Any], result: dict[str, Any], drawn: list[Path]) -> str:
    plan, proposed = manifest["plan"], result["proposed"]
    name = LABELS.get(proposed, proposed)
    lines = [
        f"# Experiment {plan['name']}", "",
        "**All data is simulated.** " + plan["question"], "",
        f"- Code version `{manifest['git_commit']}`, Aether6 {manifest['aether6_version']}, "
        f"Python {manifest['python']}, {manifest['platform']}",
        f"- Plan `{manifest['plan_sha256'][:12]}` with every setting in `plan.json`, "
        f"started {manifest['started_at']}",
        f"- Seeds {plan['first_seed']} to {plan['first_seed'] + plan['seeds'] - 1}. "
        "The controllers met identical traffic, movement, fading and faults on each seed",
        "- Every run has a line in `runs.jsonl` and in `runs.csv`, found by `case/controller/seed`",
        "", "Values are means and standard deviations over seeds. A line `Δ` gives "
        f"{name} minus that controller with the 95 % confidence interval of the paired "
        "difference. `*` marks p < 0.05 after Holm's correction over all cases and opponents of "
        "the metric.", "",
    ]  # fmt: skip
    for case, data in result["cases"].items():
        info = next(c for c in plan["cases"] if c["name"] == case)
        many = "random faults and demand per seed" if info["conditions"] == "random" else ""
        lines += [f"## {case}", ""]
        text = " ".join(x for x in (info["config"].get("description", ""), many) if x)
        lines += [f"{text} ({len(data['seeds'])} seeds)".strip(), ""]
        keys = [k for k in MAIN if data["metrics"][k]["controllers"]]
        lines.append("| Controller | " + " | ".join(
            f"{METRICS[k][0]}, {METRICS[k][1]}" for k in keys) + " |")  # fmt: skip
        lines.append("|---" * (len(keys) + 1) + "|")
        for c in result["controllers"]:
            cells, deltas = [], []
            for k in keys:
                entry, n = data["metrics"][k], digits(k)
                v = entry["controllers"].get(c)
                sd = f" ± {v['sd']:.{n}f}" if v and v["sd"] is not None else ""
                cells.append(f"{v['mean']:.{n}f}{sd}" if v else "–")
                d = entry["proposed_minus"].get(c)
                star = " *" if d and d["p_adjusted"] < 0.05 else ""
                deltas.append(
                    f"{d['mean']:+.{n}f} [{d['low']:+.{n}f}, {d['high']:+.{n}f}]{star}" if d else ""
                )
            lines.append(f"| {LABELS.get(c, c)} | " + " | ".join(cells) + " |")
            if c != proposed:
                lines.append("| Δ | " + " | ".join(deltas) + " |")
        lines.append("")
    pictures = [p for p in drawn if p.suffix == ".svg"]
    if pictures:
        lines += ["## Figures", ""]
        lines += [f"![{p.stem.replace('_', ' ')}]({p.relative_to(p.parents[1])})" for p in pictures]
        lines.append("")
    lines += [
        "## Limits", "",
        "Results hold for this simulator and these scenarios only. The twin shares most of the "
        "simulator's equations. Computing times depend on the machine and its other work. See "
        "`docs/limitations.md`.", "",
    ]  # fmt: skip
    return "\n".join(lines)


def spread(values: list[float]) -> tuple[float, float]:
    """Mean and half width of the 95 % confidence interval."""
    from scipy import stats

    x = np.asarray(values, dtype=float)
    if len(x) < 2:
        return float(x.mean()), 0.0
    return float(x.mean()), float(stats.t.ppf(0.975, len(x) - 1) * x.std(ddof=1) / np.sqrt(len(x)))
