"""Configuration validation, saved results and the command line."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from backend.cli import main
from backend.simulation.config import load_config
from backend.simulation.recorder import TABLES

from .conftest import ROOT, make_config

DEFAULT = str(ROOT / "configs/default.yaml")


@pytest.mark.parametrize(
    "overrides",
    [
        {"unknown_key": 1},
        {"radio__carier_frequency_ghz": 3},
        {"radio__num_prb": 10_000},
        {"duration_s": 10.5},
        {"duration_s": 5},
        {"telemetry__interval_s": 0.5},
        {"name": "../escape"},
        {"topology__macro__tx_power_dbm": 50},
        {"events": [{"type": "bs_failure", "target": "BS-099", "time_s": 1}]},
        {"events": [{"type": "traffic_scale", "factor": 2, "radius_m": 5, "time_s": 1}]},
        {"traffic__scale": float("nan")},
    ],
    ids=str,
)
def test_invalid_configuration_is_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        make_config(**overrides)


def test_profile_can_be_partly_overridden() -> None:
    radio = make_config(radio__profile="28GHz", radio__array_gain_db=10).radio
    assert (radio.carrier_frequency_ghz, radio.array_gain_db) == (28.0, 10)


def test_yaml_cannot_construct_python_objects(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("name: !!python/object/apply:os.system ['true']")
    with pytest.raises(yaml.YAMLError):
        load_config(path)


@pytest.mark.parametrize("fmt", ["csv", "parquet"])
def test_run_saves_traceable_results(tmp_path: Path, fmt: str) -> None:
    arguments = ["run", "--config", DEFAULT, "--duration", "70", "--seed", "5", "--quiet"]
    assert main([*arguments, "--out", str(tmp_path), "--format", fmt]) == 0
    (folder,) = tmp_path.iterdir()
    report = json.loads((folder / "summary.json").read_text())
    assert report["data_kind"] == "simulated"
    assert report["completed"] is True
    assert report["seed"] == 5
    # The saved configuration alone is enough to repeat the run
    assert load_config(folder / "config.yaml").digest() == report["config_sha256"]
    rows = {"network": 70, "base_stations": 70 * 7, "devices": 70 * 150, "ground_truth": 70 * 7}
    for name in TABLES:
        file = folder / f"{name}.{fmt}"
        if fmt == "csv":
            with file.open() as f:
                assert len(list(csv.DictReader(f))) == rows[name]
        else:
            import pyarrow.parquet as pq

            table = pq.read_table(file)
            assert table.num_rows == rows[name]
            assert table.schema.metadata[b"data_kind"] == b"simulated"


def test_cli_reports_errors_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["run", "--config", str(tmp_path / "missing.yaml")]) == 2
    assert main(["run", "--config", DEFAULT, "--set", "nonsense"]) == 2
    assert main(["run", "--config", DEFAULT, "--set", "radio.profile=9THz"]) == 2
    assert "radio.profile" in capsys.readouterr().err


def test_show_config_round_trips(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["show-config", "--config", DEFAULT]) == 0
    path = tmp_path / "resolved.yaml"
    path.write_text(capsys.readouterr().out)
    assert load_config(path) == load_config(DEFAULT)
