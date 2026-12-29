"""Server settings, read from AETHER6_* environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8000
    database: Path = ROOT / "runs/aether6.db"
    allowed_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1")
    scenarios: Path = ROOT / "configs"
    frontend: Path = ROOT / "frontend/dist"
    models: Path = ROOT / "models/default"
    experiments: Path = ROOT / "runs/experiments"
    experiment_jobs: int = max((os.cpu_count() or 2) // 2, 1)  # leaves room for the dashboard
    refresh_hz: float = 5.0
    kept_runs: int = 20
    # Upper bound on devices x base stations accepted over the API, to protect memory
    max_links: int = 200_000

    @classmethod
    def from_environment(cls) -> Settings:
        env = os.environ
        values: dict[str, object] = {}
        for name, convert in (
            ("host", str),
            ("port", int),
            ("database", Path),
            ("models", Path),
            ("experiments", Path),
            ("experiment_jobs", int),
            ("refresh_hz", float),
            ("kept_runs", int),
        ):
            raw = env.get(f"AETHER6_{name.upper()}")
            if raw:
                values[name] = convert(raw)
        for name in ("allowed_origins", "allowed_hosts"):
            raw = env.get(f"AETHER6_{name.upper()}")
            if raw:
                values[name] = tuple(part.strip() for part in raw.split(","))
        settings = cls(**values)  # type: ignore[arg-type]
        if not 1 <= settings.refresh_hz <= 20:
            raise ValueError("AETHER6_REFRESH_HZ must be within [1, 20]")
        return settings
