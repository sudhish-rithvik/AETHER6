"""Measure simulator speed and memory on this machine. Each case runs in a fresh process."""

from __future__ import annotations

import argparse
import platform
import resource
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = {  # label: (scale of the default device counts, macro sites, spacing in metres)
    "7 sites, 150 devices (default)": (1, 7, 350),
    "19 sites, 600 devices": (4, 19, 220),
    "37 sites, 1500 devices": (10, 37, 160),
}


def measure(factor: int, sites: int, spacing: float, seconds: float) -> None:
    from backend.simulation.config import DevicesConfig, load_config
    from backend.simulation.engine import SimulationEngine

    counts = {
        f"devices.classes.{name}.count": c.count * factor
        for name, c in DevicesConfig().classes.items()
    }
    overrides = {
        "topology.num_macro": sites,
        "topology.inter_site_distance_m": spacing,
        "duration_s": 100_000,
        **counts,
    }
    engine = SimulationEngine(load_config(ROOT / "configs/default.yaml", overrides))
    for _ in range(20):
        engine.step()
    start = time.perf_counter()
    ticks = 0
    while time.perf_counter() - start < seconds:
        engine.step()
        ticks += 1
    per_tick = (time.perf_counter() - start) / ticks
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mb = peak / (1024**2 if sys.platform == "darwin" else 1024)
    speed = engine.config.time_step_s / per_tick
    print(f"{per_tick * 1e3:8.2f} ms/tick {speed:8.0f}x real time {peak_mb:7.0f} MB peak")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=5.0, help="measuring time per case")
    parser.add_argument("--case", nargs=3, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.case:
        factor, sites, spacing = args.case
        measure(int(factor), int(sites), float(spacing), args.seconds)
        return
    print(f"{platform.platform()}, Python {platform.python_version()}")
    # One case at a time, so that the measurements do not compete for the processor
    for label, case in CASES.items():
        print(f"{label:<32}", end="", flush=True)
        command = [sys.executable, __file__, "--seconds", str(args.seconds), "--case"]
        subprocess.run([*command, *map(str, case)], check=True)


if __name__ == "__main__":
    main()
