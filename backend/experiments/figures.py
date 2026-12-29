"""Figures for papers, as SVG, PNG and PDF (needs `uv sync --extra report`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.figure import Figure

from .report import LABELS, spread
from .statistics import METRICS

BLUE, ORANGE, AQUA, GREY = "#257de0", "#f47230", "#00b894", "#8a8d93"
INK, MUTED, GRID = "#191919", "#666666", "#e6e7ea"
STYLE = {
    "font.family": "sans-serif", "font.size": 8, "axes.titlesize": 9, "axes.titleweight": "bold",
    "axes.titlelocation": "left", "axes.edgecolor": GRID, "axes.labelcolor": MUTED,
    "xtick.color": MUTED, "ytick.color": INK, "text.color": INK, "axes.grid": True,
    "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True, "axes.spines.top": False,
    "axes.spines.right": False, "axes.spines.left": False, "legend.frameon": False,
    "svg.fonttype": "none", "svg.hashsalt": "aether6", "figure.dpi": 100, "savefig.dpi": 300,
}  # fmt: skip


def draw(
    folder: Path, rows: list[dict[str, Any]], result: dict[str, Any], random_cases: set[str]
) -> list[Path]:
    out = folder / "figures"
    out.mkdir(exist_ok=True)
    made: list[Path] = []
    with plt.style.context(STYLE):
        figures = {"differences": differences(result)}
        for case in result["cases"]:
            figures[f"power_and_quality_{case}"] = trade_off(result, case)
            if case not in random_cases:  # there, each seed has its own course of events
                figures[f"timeline_{case}"] = timeline(rows, result, case)
        for name, figure in figures.items():
            if figure is None:
                continue
            for kind in ("svg", "png", "pdf"):
                path = out / f"{name}.{kind}"
                extra = {"svg": {"Date": None}, "pdf": {"CreationDate": None}}.get(kind)
                figure.savefig(path, bbox_inches="tight", metadata=extra)
                made.append(path)
            plt.close(figure)
    return made


def differences(
    result: dict[str, Any], keys: tuple[str, ...] = ("quality", "critical", "loss", "power")
) -> Figure | None:
    """Aether6 minus every other controller, with 95 % confidence intervals."""
    others = [c for c in result["controllers"] if c != result["proposed"]]
    cases = [c for c, d in result["cases"].items() if len(d["seeds"]) > 1]
    if not others or not cases:
        return None
    height = 0.75 + len(cases) * (0.5 + 0.17 * len(others))
    figure, axes = plt.subplots(
        len(cases), len(keys), figsize=(7.2, height), squeeze=False, sharey=True,
        layout="constrained",
    )  # fmt: skip
    for i, case in enumerate(cases):
        for j, key in enumerate(keys):
            ax = axes[i, j]
            label, unit, better, _ = METRICS[key]
            for y, c in enumerate(others):
                d = result["cases"][case]["metrics"][key]["proposed_minus"].get(c)
                if d is None:
                    continue
                clear = d["p_adjusted"] < 0.05
                colour = (BLUE if d["mean"] * better > 0 else ORANGE) if clear else GREY
                ax.plot([d["low"], d["high"]], [y, y], color=colour, lw=1.5,
                        solid_capstyle="round")  # fmt: skip
                ax.plot(d["mean"], y, "o", ms=4, color=colour, mec="white", mew=0.5)
            ax.axvline(0, color=MUTED, lw=0.8)
            ax.set_ylim(len(others) - 0.4, -0.6)
            ax.set_yticks(range(len(others)), [LABELS.get(c, c) for c in others])
            ax.tick_params(length=0, labelsize=7)
            ax.locator_params(axis="x", nbins=4)
            ax.grid(axis="y", visible=False)
            if i == 0:
                unit = "points" if unit == "%" else unit
                ax.set_title(f"{label},\n{unit}\n", fontsize=7.5)
            if j == 0:
                ax.annotate(case.replace("_", " "), (0, 1),
                            xycoords="axes fraction", xytext=(-2, 4),
                            textcoords="offset points", ha="right", color=MUTED)  # fmt: skip
    name = LABELS.get(result["proposed"], result["proposed"])
    figure.supxlabel(
        f"{name} minus the controller on the left, 95 % confidence interval. Blue: clearly "
        "better, orange: clearly worse,\ngrey: no clear difference (Holm-adjusted p ≥ 0.05). "
        "Simulated data.",
        fontsize=7, color=MUTED,
    )  # fmt: skip
    return figure


def trade_off(result: dict[str, Any], case: str) -> Figure | None:
    entry = result["cases"][case]["metrics"]
    power, quality = entry["power"]["controllers"], entry["quality"]["controllers"]
    if len(power) < 3:
        return None
    figure, ax = plt.subplots(figsize=(3.5, 2.7), layout="constrained")
    points = []
    for c in power:
        x, y = power[c]["mean"], quality[c]["mean"]
        mine = c == result["proposed"]
        ax.plot(x, y, "o", ms=8 if mine else 6, color=BLUE if mine else GREY, mec="white", mew=1)
        points.append((x, y, LABELS.get(c, c), mine))
    # Controllers at (almost) the same point share one label
    span = [max(np.ptp([p[k] for p in points]), 1e-9) for k in (0, 1)]
    groups: list[list[tuple[float, float, str, bool]]] = []
    for p in sorted(points):
        near = next((g for g in groups if abs(g[0][0] - p[0]) < 0.05 * span[0]
                     and abs(g[0][1] - p[1]) < 0.07 * span[1]), None)  # fmt: skip
        near.append(p) if near else groups.append([p])
    middle = (min(p[0] for p in points) + max(p[0] for p in points)) / 2
    for g in groups:
        right = g[0][0] > middle
        text = "\n".join(p[2] for p in g)
        ax.annotate(text, g[0][:2], xytext=(-7 if right else 7, 0), textcoords="offset points",
                    ha="right" if right else "left", va="center", fontsize=7,
                    fontweight="bold" if len(g) == 1 and g[0][3] else "normal")  # fmt: skip
    ax.margins(0.12, 0.14)
    ax.set_xlabel("Mean power, W")
    ax.set_ylabel("Devices with their quality target met, %")
    ax.set_title(case.replace("_", " "))
    return figure


def timeline(rows: list[dict[str, Any]], result: dict[str, Any], case: str) -> Figure | None:
    """Course of quality and power, averaged over seeds, for at most three controllers."""
    wanted = [result["proposed"], *(c for c in ("reactive", "none") if c in result["controllers"])]
    wanted = list(dict.fromkeys(wanted))[:3]
    seeds = result["cases"][case]["seeds"]
    if not seeds:
        return None
    panels = (("qos_satisfied_ratio", "Quality target met, %", 100.0), ("power_w", "Power, W", 1.0))
    figure, axes = plt.subplots(2, 1, figsize=(3.5, 3.4), sharex=True, layout="constrained")
    for c, colour in zip(wanted, (BLUE, ORANGE, AQUA), strict=False):
        lines = [r["timeline"] for r in rows
                 if r["case"] == case and r["controller"] == c and r["seed"] in seeds]  # fmt: skip
        time_s = np.array(lines[0]["timestamp_s"], dtype=float)
        for ax, (key, label, factor) in zip(axes, panels, strict=True):
            data = factor * np.array([line[key] for line in lines], dtype=float)
            middle, half = np.array([spread(list(v)) for v in data.T]).T
            ax.fill_between(time_s, middle - half, middle + half, color=colour, alpha=0.18, lw=0)
            ax.plot(time_s, middle, color=colour, lw=1.6, label=LABELS.get(c, c))
            ax.set_title(label, fontsize=8)
    axes[1].set_xlabel("Simulated time, s (bands: 95 % confidence interval over seeds)")
    marks = axes[0].get_legend_handles_labels()
    figure.legend(*marks, loc="outside upper left", ncols=3, fontsize=7,
                  handlelength=1.2, columnspacing=1.2)  # fmt: skip
    return figure
