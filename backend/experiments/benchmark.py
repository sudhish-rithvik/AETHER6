"""Runs a planned experiment: scenarios x controllers x seeds.

Every finished run is appended to `runs.jsonl` at once. An interrupted experiment therefore
continues where it stopped, and every number in a report can be traced to its line there.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
from collections.abc import Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend import __version__
from backend.controllers.variants import ALL
from backend.intelligence.datasets import random_conditions
from backend.simulation.config import SimulationConfig, load_config
from backend.simulation.recorder import git_commit

from .compare import run_one

Progress = Callable[[int, int, dict[str, Any] | None], None]


class Case(BaseModel):
    """One scenario. `conditions: random` draws faults and demand anew for every seed."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    config: SimulationConfig
    conditions: Literal["fixed", "random"] = "fixed"

    def for_seed(self, seed: int) -> SimulationConfig:
        config = self.config.model_copy(update={"seed": seed})
        return random_conditions(config, seed) if self.conditions == "random" else config


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    question: str = ""
    controllers: list[str] = Field(min_length=1, max_length=20)
    proposed: str = Field(description="compared with every other controller")
    first_seed: int = Field(1, ge=0)
    seeds: int = Field(ge=1, le=200)
    cases: list[Case] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def _known(self) -> Plan:
        for name in self.controllers:
            if name not in ALL:
                raise ValueError(f"unknown controller {name!r}; choose from {', '.join(ALL)}")
        if self.proposed not in self.controllers:
            raise ValueError("`proposed` must be one of the controllers")
        for group in (self.controllers, [c.name for c in self.cases]):
            if len(set(group)) != len(group):
                raise ValueError("controllers and case names must not repeat")
        return self

    @property
    def seed_list(self) -> list[int]:
        return list(range(self.first_seed, self.first_seed + self.seeds))

    @property
    def size(self) -> int:
        return len(self.cases) * len(self.controllers) * self.seeds

    def digest(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def load_plan(path: Path) -> Plan:
    """Reads a YAML plan, whose cases name scenario files relative to `configs/`."""
    raw = yaml.safe_load(path.read_text("utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path} is not an experiment plan")
    folder = path.resolve().parents[1]
    cases = []
    for case in raw.pop("cases", []):
        file = (folder / case["scenario"]).resolve()
        if not file.is_relative_to(folder):
            raise ValueError(f"scenario {case['scenario']!r} is outside {folder}")
        cases.append(
            {"name": case.get("name", file.stem), "conditions": case.get("conditions", "fixed"),
             "config": load_config(file, case.get("set", {}))}
        )  # fmt: skip
    return Plan.model_validate(raw | {"cases": cases})


def _key(case: str, controller: str, seed: int) -> str:
    return f"{case}/{controller}/{seed}"


def _run(job: tuple[str, SimulationConfig, str]) -> dict[str, Any]:
    case, config, controller = job
    result = run_one(config, controller)
    return {
        "id": _key(case, controller, config.seed), "case": case,
        "config_sha256": config.digest(),
    } | result  # fmt: skip


def read_runs(folder: Path) -> list[dict[str, Any]]:
    path = folder / "runs.jsonl"
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text("utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # cut short by an interruption, or empty; such a run is repeated
    return rows


def run_plan(
    plan: Plan, folder: Path, jobs: int = 0, progress: Progress | None = None,
    cancel: Event | None = None,
) -> bool:  # fmt: skip
    """Runs what is still missing. Returns False if cancelled before the end."""
    folder.mkdir(parents=True, exist_ok=True)
    manifest = folder / "plan.json"
    if manifest.is_file():
        old = json.loads(manifest.read_text("utf-8"))
        if old["plan_sha256"] != plan.digest():
            raise ValueError(f"{folder} holds another experiment; choose another folder")
        if old["git_commit"] != git_commit():
            raise ValueError(
                f"{folder} was started with code {old['git_commit']}; use a new folder"
            )
    else:
        manifest.write_text(json.dumps({
            "data_kind": "simulated", "plan": plan.model_dump(mode="json"),
            "plan_sha256": plan.digest(), "aether6_version": __version__,
            "git_commit": git_commit(), "started_at": datetime.now(UTC).isoformat("T", "seconds"),
            "platform": platform.platform(), "python": platform.python_version(),
            "inputs": _input_hashes(plan),
        }, indent=1), "utf-8")  # fmt: skip
    done = {r["id"] for r in read_runs(folder)}
    # Seed by seed, so that an unfinished experiment still has complete pairs
    todo = [
        (case.name, case.for_seed(seed), controller)
        for seed in plan.seed_list
        for case in plan.cases
        for controller in plan.controllers
        if _key(case.name, controller, seed) not in done
    ]
    finished = plan.size - len(todo)
    if progress:
        progress(finished, plan.size, None)
    if not todo:
        return True
    workers = min(jobs or max((os.cpu_count() or 2) - 2, 1), len(todo))
    lines = (folder / "runs.jsonl").open("a", buffering=1, encoding="utf-8")
    with ProcessPoolExecutor(workers) as pool, lines as out:
        out.write("\n")  # ends a line that an interruption may have cut short
        waiting = iter(todo)
        running: set[Future[dict[str, Any]]] = set()

        def fill(limit: int) -> None:
            for job in _take(waiting, limit - len(running)):
                running.add(pool.submit(_run, job))

        fill(workers + 1)
        while running:
            ready, _ = wait(running, timeout=0.5, return_when=FIRST_COMPLETED)
            for future in ready:
                running.discard(future)
                row = future.result()
                out.write(json.dumps(row, allow_nan=False) + "\n")
                finished += 1
                if progress:
                    progress(finished, plan.size, row)
            if cancel is not None and cancel.is_set():
                for worker in list((pool._processes or {}).values()):
                    worker.terminate()  # unfinished runs are repeated when it is continued
                break
            fill(workers + 1)
    return finished == plan.size


def _take(items: Iterable[Any], count: int) -> list[Any]:
    out: list[Any] = []
    if count <= 0:
        return out
    for item in items:
        out.append(item)
        if len(out) == count:
            break
    return out


def _input_hashes(plan: Plan) -> dict[str, str]:
    """Fingerprints of the files that a run needs besides the code: policies and loss maps."""
    from backend.rl.policy import FOLDER
    from backend.simulation import loss_map

    files = [FOLDER / f"{c}.npz" for c in plan.controllers]
    maps = {c.config.radio.loss_map for c in plan.cases} - {None}
    files += [loss_map.FOLDER / f"{name}.npz" for name in sorted(str(m) for m in maps)]
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}
