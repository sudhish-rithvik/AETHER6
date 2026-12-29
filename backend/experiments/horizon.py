"""Does it pay to adapt how far the twin looks ahead?

At fixed times the twin picks an option at each of several horizons. What every pick is really worth
comes from copies of the network with its exact future. A rule that adapts the horizon to the
situation can only help if the best horizon depends on something visible beforehand. This is tested
by choosing the horizon per situation on one half of the seeds and measuring it on the other half.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from backend.controllers.base import observation
from backend.digital_twin.counterfactual import evaluate
from backend.digital_twin.state_manager import StateManager
from backend.digital_twin.synchronization import DigitalTwin
from backend.simulation.config import SimulationConfig
from backend.simulation.engine import SimulationEngine

from .compare import paired_difference
from .twin_accuracy import candidate_options, published_cases, true_outcome, worth

HORIZONS_S = (5, 10, 20, 40, 80)
JUDGED_OVER_S = (20, 60)  # an action is worth what it does over this time if it stays in place
FIRST_S, EVERY_S = 45, 40
SITUATIONS: dict[str, Callable[[dict[str, Any]], bool]] = {
    "network is busy": lambda c: c["load"] > 0.8,
    "demand is changing": lambda c: c["load_change"] > 0.05,
    "a station is worn": lambda c: c["health"] < 0.9,
    "twin is inaccurate": lambda c: c["twin_error"] > 0.05,
}


def run_one(job: tuple[str, SimulationConfig, SimulationConfig]) -> list[dict[str, Any]]:
    name, config, believed = job
    engine = SimulationEngine(config)
    twin = DigitalTwin(StateManager(believed, 0))
    past: list[np.ndarray] = []
    rows = []
    while not engine.finished:
        sample = engine.step()
        if sample is None:
            continue
        seen = observation(sample)
        twin.observe(seen)
        past.append(np.asarray(seen.base_stations["resource_utilisation"], dtype=float))
        time_s = round(sample.time_s)
        if time_s < FIRST_S or (time_s - FIRST_S) % EVERY_S:
            continue
        if time_s + max(JUDGED_OVER_S) > config.duration_s:
            continue
        options = candidate_options(seen, config)
        picks = {
            h: int(np.argmax([worth(o) for o in evaluate(twin.state, options, h, 4)]))
            for h in HORIZONS_S
        }
        value = {
            over: [worth(true_outcome(engine, o, over)) for o in options] for over in JUDGED_OVER_S
        }
        health = np.asarray(seen.base_stations["health_reading"], dtype=float)
        rows.append(
            {
                "case": name, "seed": config.seed, "time_s": time_s,
                "load": float(past[-1].max()),
                "load_change": float(
                    np.abs(np.mean(past[-10:], 0) - np.mean(past[-30:-10], 0)).max()
                ),
                "health": float(np.nanmin(health)) if np.isfinite(health).any() else 1.0,
                "twin_error": float(twin.error or 0.0),
                "loss": {
                    str(over): {str(h): max(v) - v[picks[h]] for h in HORIZONS_S}
                    for over, v in value.items()
                },
            }
        )  # fmt: skip
    return rows


def analyse(rows: Sequence[dict[str, Any]], over: int) -> dict[str, Any]:
    """Losses are points below the best option; seeds with even numbers are used for choosing."""
    keys = [str(h) for h in HORIZONS_S]
    loss = np.array([[r["loss"][str(over)][k] for k in keys] for r in rows])
    seeds = np.array([r["seed"] for r in rows])
    fit = seeds % 2 == 0
    fixed = int(loss[fit].mean(0).argmin())
    test_seeds = np.unique(seeds[~fit])

    def by_seed(values: np.ndarray) -> list[float]:
        return [float(values[seeds == s].mean()) for s in test_seeds]

    out: dict[str, Any] = {
        "decisions": len(rows),
        "mean_loss": dict(zip(keys, loss.mean(0).tolist(), strict=True)),
        "best_fixed_s": HORIZONS_S[fixed],
        "loss_fixed": float(loss[~fit, fixed].mean()),
        "loss_if_the_best_horizon_were_known": float(loss[~fit].min(1).mean()),
        "situations": {},
    }
    for name, test in SITUATIONS.items():
        flag = np.array([test(r) for r in rows])
        choice = np.full(len(rows), fixed)
        for side in (flag, ~flag):
            if (side & fit).sum() >= 10:
                choice[side] = int(loss[side & fit].mean(0).argmin())
        adapted = loss[np.arange(len(rows)), choice]
        gain = paired_difference(by_seed(adapted), by_seed(loss[:, fixed]))
        out["situations"][name] = {
            "share": float(flag.mean()),
            "horizon_if_so_s": HORIZONS_S[int(choice[flag][0])] if flag.any() else None,
            "horizon_otherwise_s": HORIZONS_S[int(choice[~flag][0])] if (~flag).any() else None,
            "change_of_loss": gain.mean, "low": gain.low, "high": gain.high,
        }  # fmt: skip
    return out


def study(configs: Path, seeds: Sequence[int], jobs: int = 0) -> dict[str, Any]:
    cases = published_cases(configs, seeds)
    with ProcessPoolExecutor(jobs or max((os.cpu_count() or 2) - 2, 1)) as pool:
        rows = [row for part in pool.map(run_one, cases) for row in part]
    return {
        "data_kind": "simulated", "seeds": list(seeds), "horizons_s": HORIZONS_S,
        "judged_over_s": {str(over): analyse(rows, over) for over in JUDGED_OVER_S}, "rows": rows,
    }  # fmt: skip
