from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.simulation.config import SimulationConfig, load_config
from backend.simulation.engine import SimulationEngine

ROOT = Path(__file__).resolve().parents[2]


def make_config(**overrides: Any) -> SimulationConfig:
    """Default scenario with dotted keys written as double underscores."""
    values = {k.replace("__", "."): v for k, v in overrides.items()}
    return load_config(ROOT / "configs/default.yaml", {"duration_s": 60, **values})


@pytest.fixture
def engine() -> SimulationEngine:
    return SimulationEngine(make_config())


def steps(engine: SimulationEngine, count: int) -> None:
    for _ in range(count):
        engine.step()
