"""Labelled datasets from randomised simulation runs.

A dataset is a folder with one Parquet file per run and `metadata.json`. Whole runs belong to one
split, so that neighbouring samples of one run never end up on both sides.
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from backend import __version__
from backend.controllers.base import Controller, ControlLoop
from backend.simulation.config import SimulationConfig
from backend.simulation.engine import SimulationEngine
from backend.simulation.recorder import git_commit
from backend.simulation.units import BoolArray, FloatArray

from .features import CHANNELS, channel_array, neighbour_index

SPLITS = {"train": 0.55, "validation": 0.2, "test": 0.25}
FAULTS = ("degradation", "backhaul", "interference", "outage")
INTERFERENCE_RADIUS_M = 250.0
MAX_FAILURE_HEALTH = 0.6


def random_scenario(base: SimulationConfig, seed: int) -> SimulationConfig:
    """Random load and faults. The generator is separate from the simulation's own streams."""
    rng = np.random.default_rng([seed, 4])
    ids, length = base.base_station_ids, base.duration_s
    area = (base.topology.area_width_m, base.topology.area_height_m)
    events: list[dict[str, Any]] = []

    def start() -> float:
        return float(round(rng.uniform(70, length - 60)))

    def point() -> dict[str, float]:
        return {"x_m": float(rng.uniform(0, area[0])), "y_m": float(rng.uniform(0, area[1]))}

    for _ in range(rng.integers(1, 4)):
        # A third of the degradations stop before the station fails
        failure_health = float(rng.uniform(0.0, MAX_FAILURE_HEALTH))
        harmless = rng.uniform() < 1 / 3
        reach = float(rng.uniform(80, 400))
        events.append(
            {
                "type": "bs_degradation",
                "target": str(rng.choice(ids)),
                "time_s": start(),
                "time_to_failure_s": reach,
                "duration_s": reach + float(rng.uniform(30, 150)),
                "shape": float(np.exp(rng.uniform(np.log(0.5), np.log(3)))),
                "failure_health": failure_health,
                "lowest_health": float(rng.uniform(failure_health + 0.05, 0.9)) if harmless else 0,
                "sensor_visibility": float(rng.choice([1.0, 0.5, 0.15])),
            }
        )
    for _ in range(rng.integers(0, 2)):  # no warning at all: nobody can predict these
        events.append(
            {"type": "bs_failure", "target": str(rng.choice(ids)), "time_s": start(),
             "duration_s": float(rng.uniform(60, 200))}
        )  # fmt: skip
    for _ in range(rng.integers(0, 2)):
        events.append(
            {"type": "backhaul_degradation", "target": str(rng.choice(ids)), "time_s": start(),
             "duration_s": float(rng.uniform(60, 200)),
             "capacity_factor": float(rng.uniform(0.0, 0.1))}
        )  # fmt: skip
    for _ in range(rng.integers(0, 2)):
        events.append(
            {"type": "interference", "time_s": start(), "position": point(),
             "duration_s": float(rng.uniform(60, 200)), "power_dbm": float(rng.uniform(40, 55))}
        )  # fmt: skip
    for _ in range(rng.integers(0, 4)):
        events.append(
            {"type": "traffic_scale", "time_s": start(), "center": point(),
             "radius_m": float(rng.uniform(150, 400)), "factor": float(rng.uniform(2, 6)),
             "duration_s": float(rng.uniform(40, 200))}
        )  # fmt: skip
    values = base.model_dump()
    values.update(name=f"random_{seed}", seed=seed, events=events)
    values["traffic"].update(
        scale=float(rng.uniform(0.4, 2.5)),
        daily_amplitude=float(rng.uniform(0, 0.8)),
        daily_period_s=float(rng.uniform(300, 1200)),
    )
    return SimulationConfig.model_validate(values)


def random_conditions(base: SimulationConfig, seed: int) -> SimulationConfig:
    """Random faults as above, at a random demand from a quiet night to an overloaded network."""
    rng = np.random.default_rng([seed, 9])
    config = random_scenario(base, seed)
    traffic = config.traffic.model_copy(update={"scale": float(np.exp(rng.uniform(-1.3, 0.7)))})
    return config.model_copy(update={"traffic": traffic})


def simulate(config: SimulationConfig, controller: Controller | None = None) -> pa.Table:
    """One row per station and second: observable channels, then `label_` columns."""
    engine = SimulationEngine(config)
    loop = ControlLoop(engine, controller)
    tables, states, truth = [], [], []
    interferers = [e for e in config.events if e.type == "interference"]
    position = engine.stations.position
    disturbed = []
    while not engine.finished:
        sample = loop.step()
        if sample is None:
            continue
        tables.append(sample.base_stations)
        states.append([s == "active" for s in sample.base_stations["state"]])
        truth.append(sample.ground_truth)
        near = np.zeros(len(position), dtype=bool)
        for e in interferers:
            if e.time_s < sample.time_s <= e.time_s + (e.duration_s or np.inf):
                gap = np.hypot(*(position - [e.position.x_m, e.position.y_m]).T)
                near |= gap <= INTERFERENCE_RADIUS_M
        disturbed.append(near)
    data = channel_array(tables)
    steps, count, _ = data.shape
    columns: dict[str, Any] = {
        "time_s": np.repeat([t["timestamp_s"][0] for t in tables], count),
        "station": np.tile(np.arange(count), steps),
        "x_m": np.tile(position[:, 0], steps),
        "y_m": np.tile(position[:, 1], steps),
        "active": np.asarray(states).ravel(),
    }
    columns |= {c: data[:, :, k].ravel().astype(np.float32) for k, c in enumerate(CHANNELS)}
    columns["label_failed"] = np.concatenate([t["failed"] for t in truth])
    columns["label_health"] = np.concatenate([t["true_health"] for t in truth])
    columns["label_backhaul"] = np.concatenate([t["backhaul_capacity_factor"] for t in truth])
    columns["label_interference"] = np.concatenate(disturbed)
    return pa.table(columns).replace_schema_metadata({"data_kind": "simulated"})


def _write(job: tuple[SimulationConfig, Path]) -> dict[str, Any]:
    config, path = job
    table = simulate(config)
    pq.write_table(table, path, compression="zstd")
    return {"seed": config.seed, "file": path.name, "rows": table.num_rows,
            "config_sha256": config.digest(), "config": config.model_dump(mode="json")}  # fmt: skip


def generate(
    base: SimulationConfig, runs: int, first_seed: int, folder: Path, jobs: int = 0
) -> dict[str, Any]:
    if runs < 5:
        raise ValueError("a dataset needs at least 5 runs to fill every split")
    folder.mkdir(parents=True, exist_ok=False)
    configs = [random_scenario(base, first_seed + i) for i in range(runs)]
    work = [(c, folder / f"run_{c.seed:05d}.parquet") for c in configs]
    with ProcessPoolExecutor(jobs or max((os.cpu_count() or 2) - 2, 1)) as pool:
        entries = list(pool.map(_write, work))
    n_train = round(runs * SPLITS["train"])
    n_validation = max(round(runs * SPLITS["validation"]), 1)
    for i, entry in enumerate(entries):
        entry["split"] = (
            "train" if i < n_train else "validation" if i < n_train + n_validation else "test"
        )
    metadata = {
        "data_kind": "simulated",
        "aether6_version": __version__,
        "git_commit": git_commit(),
        "controller": "none",
        "channels": list(CHANNELS),
        "interval_s": base.telemetry.interval_s,
        "runs": entries,
    }
    (folder / "metadata.json").write_text(json.dumps(metadata, indent=1), encoding="utf-8")
    return metadata


@dataclass(frozen=True)
class Run:
    """Arrays of one run; the first two axes are (time, station)."""

    seed: int
    time_s: FloatArray
    data: FloatArray  # (time, station, channel)
    neighbours: np.ndarray
    active: BoolArray
    failed: BoolArray
    health: FloatArray
    backhaul: FloatArray
    interference: BoolArray

    def faults(self) -> dict[str, BoolArray]:
        return {
            "degradation": (self.health < 0.9) & ~self.failed,
            "backhaul": self.backhaul < 0.5,
            "interference": self.interference,
            "outage": self.failed,
        }

    def failure_starts(self) -> list[tuple[int, int]]:
        """(time index, station) of the first failed sample of every outage."""
        begins = self.failed[1:] & ~self.failed[:-1]
        return [(int(t) + 1, int(s)) for t, s in np.argwhere(begins)]


def to_run(table: pa.Table, seed: int) -> Run:
    stations = int(table["station"].to_numpy().max()) + 1

    def grid(name: str) -> np.ndarray:
        return np.asarray(table[name].to_numpy(zero_copy_only=False)).reshape(-1, stations)

    position = np.column_stack([grid("x_m")[0], grid("y_m")[0]])
    return Run(
        seed=seed,
        time_s=grid("time_s")[:, 0],
        data=np.stack([grid(c) for c in CHANNELS], axis=-1).astype(float),
        neighbours=neighbour_index(position),
        active=grid("active"),
        failed=grid("label_failed"),
        health=grid("label_health"),
        backhaul=grid("label_backhaul"),
        interference=grid("label_interference"),
    )


def load(folder: Path, split: str) -> list[Run]:
    metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    if metadata["channels"] != list(CHANNELS):
        raise ValueError(f"{folder} was made by another version: generate it again")
    return [
        to_run(pq.read_table(folder / Path(e["file"]).name), e["seed"])
        for e in metadata["runs"]
        if e["split"] == split
    ]
