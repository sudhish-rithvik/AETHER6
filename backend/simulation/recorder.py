"""Writes a run to disk so that every number can be traced to a configuration and a seed."""

from __future__ import annotations

import csv
import importlib
import json
import platform
import subprocess
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import yaml

from backend import __version__

from .engine import SimulationEngine
from .telemetry import Table, TelemetrySample

TABLES = ("network", "base_stations", "devices", "ground_truth")
BATCH_SAMPLES = 60


class RunRecorder:
    def __init__(
        self,
        engine: SimulationEngine,
        root: Path,
        fmt: Literal["csv", "parquet"] = "csv",
        run_id: str | None = None,
    ) -> None:
        self.engine = engine
        config = engine.config
        started = datetime.now(UTC)
        self.started = started.isoformat(timespec="seconds")
        stamp = started.strftime("%Y%m%dT%H%M%S%f")[:-3]
        self.run_id = run_id or f"{config.name}-s{config.seed}-{config.digest()[:8]}-{stamp}"
        self._sinks = {
            name: (_ParquetSink if fmt == "parquet" else _CsvSink)(name) for name in TABLES
        }
        self.path = root / self.run_id
        self.path.mkdir(parents=True, exist_ok=False)
        self._buffers: dict[str, list[Table]] = {name: [] for name in TABLES}
        resolved = yaml.safe_dump(config.model_dump(mode="json"), sort_keys=False)
        (self.path / "config.yaml").write_text(resolved, encoding="utf-8")

    def record(self, sample: TelemetrySample) -> None:
        for name in TABLES:
            self._buffers[name].append(getattr(sample, name))
        if len(self._buffers["network"]) >= BATCH_SAMPLES:
            self._flush()

    def _flush(self) -> None:
        for name, tables in self._buffers.items():
            if tables:
                merged = {k: np.concatenate([np.asarray(t[k]) for t in tables]) for k in tables[0]}
                self._sinks[name].write(self.path, merged)
                tables.clear()

    def close(
        self, controller: str = "none", incidents: Sequence[Any] = (), actions: Sequence[Any] = ()
    ) -> dict[str, Any]:
        """`incidents` and `actions` are the dataclass records of the control loop."""
        self._flush()
        for sink in self._sinks.values():
            sink.close()
        with (self.path / "events.jsonl").open("w", encoding="utf-8") as f:
            f.writelines(json.dumps(asdict(entry)) + "\n" for entry in self.engine.log)
        if controller != "none":
            for name, entries in (("incidents", incidents), ("actions", actions)):
                text = "".join(json.dumps(asdict(entry)) + "\n" for entry in entries)
                (self.path / f"{name}.jsonl").write_text(text, encoding="utf-8")
        report = {
            "run_id": self.run_id,
            "data_kind": "simulated",
            "completed": self.engine.finished,
            "simulated_s": self.engine.time_s,
            "started_at": self.started,
            "aether6_version": __version__,
            "git_commit": _git_commit(),
            "python": platform.python_version(),
            "numpy": np.__version__,
            "platform": platform.platform(),
            "seed": self.engine.config.seed,
            "controller": controller,
            "config_sha256": self.engine.config.digest(),
            "trajectory_sha256": self.engine.metrics.trajectory_sha256(),
            "metrics": self.engine.metrics.summary(),
        }
        (self.path / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report


class _CsvSink:
    def __init__(self, name: str) -> None:
        self.name = name

    def write(self, folder: Path, table: Table) -> None:
        path = folder / f"{self.name}.csv"
        new = not path.exists()
        with path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if new:
                writer.writerow(table)
            writer.writerows(zip(*(_text(c) for c in table.values()), strict=True))

    def close(self) -> None:
        pass


class _ParquetSink:
    def __init__(self, name: str) -> None:
        self.name = name
        self.writer: Any = None
        try:
            self.pa = importlib.import_module("pyarrow")
            self.pq = importlib.import_module("pyarrow.parquet")
        except ImportError as error:
            raise RuntimeError(
                "Parquet output needs pyarrow: run `uv sync --all-extras` or use --format csv"
            ) from error

    def write(self, folder: Path, table: Table) -> None:
        batch = self.pa.table(table)
        if self.writer is None:
            schema = batch.schema.with_metadata({"data_kind": "simulated"})
            self.writer = self.pq.ParquetWriter(folder / f"{self.name}.parquet", schema)
        self.writer.write_table(batch.cast(self.writer.schema))

    def close(self) -> None:
        if self.writer is not None:
            self.writer.close()


def _text(column: np.ndarray) -> list[Any]:
    if column.dtype.kind == "f":
        return ["" if np.isnan(v) else f"{v:.8g}" for v in column]
    if column.dtype.kind == "b":
        return [int(v) for v in column]
    return column.tolist()


def _git_commit() -> str | None:
    """Commit of the source tree, marked when it has uncommitted changes."""
    root = Path(__file__).resolve().parents[2]
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, timeout=5
        )
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if head.returncode != 0:
        return None
    return head.stdout.strip() + ("-dirty" if status.stdout.strip() else "")
