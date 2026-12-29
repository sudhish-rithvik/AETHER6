"""How well does the twin foresee the effect of an action?

At fixed times the real network is copied twice with its exact future: one copy carries out an
action, the other does not. The difference is the true effect, which only a simulation can reveal.
The twin has to predict it from telemetry. These copies serve as the answer key only.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from backend.controllers.base import Action, Observation, execute, observation
from backend.digital_twin.counterfactual import Option, Outcome, evaluate, summarise
from backend.digital_twin.state_manager import StateManager
from backend.digital_twin.synchronization import DigitalTwin, TwinSettings
from backend.simulation.config import SimulationConfig, load_config
from backend.simulation.engine import SimulationEngine

FIRST_S, EVERY_S = 45, 40
JUDGED = ("qos_satisfied_ratio", "power_w", "peak_load", "throughput_mbps")
WATTS_PER_QOS_POINT = 10.0  # one point of satisfied devices is worth this much power


@dataclass(frozen=True)
class Job:
    config: SimulationConfig
    believed: SimulationConfig  # what the twin assumes; differs from `config` to test mismatch
    settings: TwinSettings


def candidate_options(seen: Observation, config: SimulationConfig) -> list[Option]:
    """A varied set, good and bad ideas alike. The first option is to do nothing."""
    table = seen.base_stations
    ids, state = table["base_station_id"], np.array(table["state"])
    load = np.asarray(table["resource_utilisation"])
    position = np.column_stack([table["x_m"], table["y_m"]])
    active = np.flatnonzero(state == "active")
    options = [Option("nothing")]

    def act(kind: Any, index: int, value: float | str | None = None) -> Action:
        return Action(kind, ids[index], value, "accuracy test")

    if len(active) < 2:
        return options
    busiest = int(active[np.argmax(load[active])])
    idlest = int(active[np.argmin(load[active])])
    options.append(Option("shed load", (act("set_cell_offset", busiest, -4.0),)))
    options.append(Option("drain", (act("set_cell_offset", busiest, -24.0),)))
    options.append(Option("sleep", (act("sleep", idlest),)))
    power = float(table["tx_power_dbm"][busiest])
    options.append(Option("less power", (act("set_tx_power", busiest, power - 6),)))
    options += [
        Option("wake", (act("wake", int(i)),)) for i in np.flatnonzero(state == "sleeping")[:1]
    ]
    capacity = np.asarray(table["backhaul_capacity_mbps"])
    for i in active[capacity[active] < 0.5 * capacity.max()][:1]:
        gap = np.hypot(*(position - position[i]).T)
        gap[(state != "active") | (capacity < 0.5 * capacity.max())] = np.inf
        if np.isfinite(gap).any():
            options.append(Option("relay", (act("relay_backhaul", int(i), ids[gap.argmin()]),)))
    return options


def true_outcome(engine: SimulationEngine, option: Option, horizon_s: float) -> Outcome:
    world = engine.clone()  # the exact future
    for action in option.actions:
        execute(world, action)
    samples = []
    for _ in range(round(horizon_s / world.config.time_step_s)):
        sample = world.step()
        if sample is not None:
            samples.append(sample)
    values, load = summarise(samples)
    return Outcome(option, np.array([values]), np.array([load]))


def worth(outcome: Outcome) -> float:
    """A simple yardstick to rank options for this test; not the objective of any controller."""
    points = 100 * outcome.mean("qos_satisfied_ratio")
    return points - outcome.mean("power_w") / WATTS_PER_QOS_POINT


def run_one(job: Job) -> dict[str, Any]:
    engine = SimulationEngine(job.config)
    twin = DigitalTwin(StateManager(job.believed, job.settings.seed), job.settings)
    horizon, futures = job.settings.horizon_s, job.settings.futures
    effects, choices = [], []
    while not engine.finished:
        sample = engine.step()
        if sample is None:
            continue
        seen = observation(sample)
        twin.observe(seen)
        time_s = round(sample.time_s)
        if (time_s - FIRST_S) % EVERY_S or time_s < FIRST_S:
            continue
        if time_s + horizon > job.config.duration_s:
            continue
        options = candidate_options(seen, job.config)
        predicted = evaluate(twin.state, options, horizon, futures)
        actual = [true_outcome(engine, o, horizon) for o in options]
        for p, a in zip(predicted[1:], actual[1:], strict=True):
            row: dict[str, Any] = {"option": p.option.name}
            for metric in JUDGED:
                spread = p.change(predicted[0], metric)
                truth = float(a.change(actual[0], metric)[0])
                row[metric] = {
                    "predicted": float(spread.mean()),
                    "true": truth,
                    "inside": bool(spread.min() <= truth <= spread.max()),
                }
            effects.append(row)
        real = np.array([worth(o) for o in actual])
        choices.append(
            {
                "twin": float(real[np.argmax([worth(o) for o in predicted])]),
                "nothing": float(real[0]),
                "best": float(real.max()),
                "average": float(real.mean()),
            }
        )
    checks = [
        {"error": c.error, "load": c.load_error, "persistence": c.persistence_load_error}
        for c in twin.checks
    ]
    return {"name": job.config.name, "seed": job.config.seed, "effects": effects,
            "choices": choices, "checks": checks}  # fmt: skip


def measure(
    configs: Sequence[tuple[SimulationConfig, SimulationConfig]],
    settings: TwinSettings | None = None,
    jobs: int = 0,
) -> dict[str, Any]:
    work = [Job(real, believed, settings or TwinSettings()) for real, believed in configs]
    with ProcessPoolExecutor(jobs or max((os.cpu_count() or 2) - 2, 1)) as pool:
        runs = list(pool.map(run_one, work))
    return {"data_kind": "simulated", "summary": summarise_runs(runs), "runs": runs}


def summarise_runs(runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    effects = [e for r in runs for e in r["effects"]]
    out: dict[str, Any] = {"effects": len(effects)}
    for metric in JUDGED:
        p = np.array([e[metric]["predicted"] for e in effects])
        t = np.array([e[metric]["true"] for e in effects])
        out[metric] = {
            "mean_absolute_error": float(np.abs(p - t).mean()),
            "error_of_predicting_no_effect": float(np.abs(t).mean()),
            "bias": float((p - t).mean()),
            "correlation": float(np.corrcoef(p, t)[0, 1]) if p.std() * t.std() > 0 else None,
            "inside_range": float(np.mean([e[metric]["inside"] for e in effects])),
        }
    choices = [c for r in runs for c in r["choices"]]
    out["choice"] = {k: float(np.mean([c["best"] - c[k] for c in choices]))
                     for k in ("twin", "nothing", "average")}  # fmt: skip
    checks = [c for r in runs for c in r["checks"]]
    out["sync"] = {
        "checks": len(checks),
        "error": float(np.mean([c["error"] for c in checks])),
        "load_error": float(np.mean([c["load"] for c in checks])),
        "persistence_load_error": float(np.nanmean([c["persistence"] for c in checks])),
        "share_above_limit": float(np.mean([c["error"] > 0.1 for c in checks])),
    }
    return out


# --- the published test -----------------------------------------------------------------------

SCENARIOS = {
    "busy": None,  # the default network with 2.5 times the traffic
    "backhaul failure": "04_backhaul_failure",
    "combined stress": "10_combined_stress",
    "sparse outage": "11_sparse_outage",
    "failure during sleep": "12_failure_during_sleep",
}
# What the twin believes in the busy scenario, as a change to the true value
WRONG_BELIEFS = {
    "obstacles weaker than believed": ("topology.macro.propagation.nlos_exponent", 0.4),
    "obstacles stronger than believed": ("topology.macro.propagation.nlos_exponent", -0.4),
    "links one third slower than believed": ("radio.shannon_attenuation", 0.3),
    "links one third faster than believed": ("radio.shannon_attenuation", -0.15),
}


def _hidden_wear(seed: int) -> list[dict[str, Any]]:
    """Two stations lose most of their health and no sensor shows it."""
    return [
        {"type": "bs_degradation", "target": f"BS-00{1 + (seed + shift) % 7}", "time_s": 60,
         "time_to_failure_s": 80, "lowest_health": 0.1, "sensor_visibility": 0.0}
        for shift in (0, 3)
    ]  # fmt: skip


def published_cases(
    configs: Path, seeds: Sequence[int], duration_s: float = 300
) -> list[tuple[str, SimulationConfig, SimulationConfig]]:
    default = configs / "default.yaml"
    cases = []
    for seed in seeds:
        common: dict[str, Any] = {"seed": seed, "duration_s": duration_s}
        busy = {**common, "traffic.scale": 2.5}
        for name, file in SCENARIOS.items():
            path = configs / f"scenarios/{file}.yaml" if file else default
            config = load_config(path, common if file else busy)
            cases.append((name, config, config))
        real = load_config(default, busy)
        worn = load_config(default, {**busy, "events": _hidden_wear(seed)})
        cases.append(("hidden wear", worn, worn))
        for name, (key, change) in WRONG_BELIEFS.items():
            value: Any = real
            for part in key.split("."):
                value = getattr(value, part)
            cases.append((name, real, load_config(default, {**busy, key: value + change})))
    return cases


def published_test(configs: Path, seeds: Sequence[int], jobs: int = 0) -> dict[str, Any]:
    cases = published_cases(configs, seeds)
    result = measure([(real, believed) for _, real, believed in cases], jobs=jobs)
    names = [name for name, _, _ in cases]
    runs = result.pop("runs")
    exact = [r for r, n in zip(runs, names, strict=True) if n in SCENARIOS]
    result["summary"] = summarise_runs(exact)
    result["seeds"] = list(seeds)
    result["cases"] = {
        name: summarise_runs([r for r, n in zip(runs, names, strict=True) if n == name])
        for name in dict.fromkeys(names)
    }
    by_option: dict[str, list[dict[str, Any]]] = {}
    for effect in (e for r in exact for e in r["effects"]):
        by_option.setdefault(effect["option"], []).append(effect)
    result["options"] = {
        name: {
            metric: {k: float(np.mean([e[metric][k] for e in rows])) for k in ("predicted", "true")}
            for metric in JUDGED
        }
        | {"count": len(rows)}
        for name, rows in by_option.items()
    }
    return result
