"""Aether6 command line."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .simulation.config import SimulationConfig, load_config
from .simulation.engine import SimulationEngine
from .simulation.recorder import RunRecorder
from .simulation.telemetry import TelemetrySample


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except ValidationError as error:
        print(f"Invalid configuration ({error.error_count()} problems):", file=sys.stderr)
        for item in error.errors():
            where = ".".join(str(p) for p in item["loc"]) or "configuration"
            print(f"  {where}: {item['msg']}", file=sys.stderr)
    except (ValueError, OSError, RuntimeError, yaml.YAMLError) as error:
        print(f"Error: {error}", file=sys.stderr)
    return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aether6", description="Aether6 wireless network simulator. All output is simulated."
    )
    commands = parser.add_subparsers(required=True, metavar="command")

    def with_config(name: str, help_: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_)
        sub.add_argument("--config", type=Path, required=True, help="scenario YAML file")
        sub.add_argument("--seed", type=int)
        sub.add_argument("--duration", type=float, metavar="SECONDS")
        sub.add_argument(
            "--set",
            action="append",
            default=[],
            metavar="KEY=VALUE",
            help="override any setting, e.g. --set radio.profile=28GHz (repeatable)",
        )
        return sub

    run = with_config("run", "run a scenario and save its results")
    run.add_argument("--out", type=Path, default=Path("runs"), help="results folder (runs/)")
    run.add_argument("--format", choices=["csv", "parquet"], default="csv")
    run.add_argument("--no-save", action="store_true", help="print the summary only")
    run.add_argument("--quiet", action="store_true", help="no live progress")
    run.set_defaults(handler=_run)

    show = with_config("show-config", "validate a scenario and print it fully resolved")
    show.set_defaults(handler=_show)

    serve = commands.add_parser("serve", help="start the local API and dashboard")
    serve.set_defaults(handler=_serve)
    return parser


def _serve(_: argparse.Namespace) -> int:
    from .app.main import serve  # imported late: the simulator does not need the web stack

    serve()
    return 0


def _load(args: argparse.Namespace) -> SimulationConfig:
    overrides: dict[str, Any] = {}
    for item in args.set:
        key, separator, value = item.partition("=")
        if not separator or not key:
            raise ValueError(f"--set expects KEY=VALUE, got {item!r}")
        overrides[key] = yaml.safe_load(value)
    if args.seed is not None:
        overrides["seed"] = args.seed
    if args.duration is not None:
        overrides["duration_s"] = args.duration
    return load_config(args.config, overrides)


def _show(args: argparse.Namespace) -> int:
    print(yaml.safe_dump(_load(args).model_dump(mode="json"), sort_keys=False), end="")
    return 0


def _run(args: argparse.Namespace) -> int:
    config = _load(args)
    engine = SimulationEngine(config)
    recorder = None if args.no_save else RunRecorder(engine, args.out, args.format)
    print(
        f"{config.name}: {len(engine.stations)} base stations, {len(engine.devices)} devices, "
        f"{config.duration_s:g} s, seed {config.seed}"
    )
    progress = _Progress(engine, every=max(config.duration_s / 20, config.telemetry.interval_s))

    def on_sample(sample: TelemetrySample) -> None:
        if recorder is not None:
            recorder.record(sample)
        if not args.quiet:
            progress.show(sample)

    start = time.perf_counter()
    interrupted = False
    try:
        engine.run(on_sample)
    except KeyboardInterrupt:
        interrupted = True
        print("\nInterrupted: saving the completed part.", file=sys.stderr)
    elapsed = time.perf_counter() - start
    if recorder is not None:
        recorder.close()
    _print_summary(engine, elapsed)
    if recorder is not None:
        print(f"\nSaved to {recorder.path}")
    return 130 if interrupted else 0


class _Progress:
    def __init__(self, engine: SimulationEngine, every: float) -> None:
        self.engine, self.every, self.next, self.logged = engine, every, every, 0

    def show(self, sample: TelemetrySample) -> None:
        if self.next == self.every and self.logged == 0:
            print(
                f"\n{'time':>7} {'BS up':>5} {'devices':>7} {'offered':>9} {'delivered':>9} "
                f"{'lat. mean':>9} {'loss':>7} {'power':>7}"
            )
            self.logged = -1
        for entry in self.engine.log[max(self.logged, 0) :]:
            print(f"{entry.time_s:6.0f}s   * {entry.type} {entry.target} {entry.detail}".rstrip())
        self.logged = len(self.engine.log) or -1
        if sample.time_s + 1e-9 < self.next:
            return
        self.next += self.every
        n = {k: v[0] for k, v in sample.network.items()}
        print(
            f"{sample.time_s:6.0f}s {n['active_base_stations']:5d} {n['connected_devices']:7d} "
            f"{n['offered_traffic_mbps']:4.0f} Mbps {n['throughput_mbps']:4.0f} Mbps "
            f"{n['latency_mean_ms']:6.1f} ms {n['packet_loss_ratio']:7.2%} {n['power_w']:5.0f} W"
        )


def _print_summary(engine: SimulationEngine, elapsed: float) -> None:
    m = engine.metrics.summary()
    if not m["observed_s"]:
        print("\nNo metrics: the run stopped during warm-up.")
        return

    def show(value: float | None, pattern: str) -> str:
        return "n/a" if value is None else pattern.format(value)

    rows = [
        ("Availability", show(m["availability"], "{:.3%}")),
        ("Critical availability", show(m["critical_availability"], "{:.3%}")),
        ("QoS satisfied", show(m["qos_satisfied_ratio"], "{:.3%}")),
        ("Offered traffic", show(m["offered_traffic_mbps"], "{:.1f} Mbps")),
        ("Throughput", show(m["throughput_mbps"], "{:.1f} Mbps")),
        ("Packet loss", show(m["packet_loss_ratio"], "{:.3%}")),
        (
            "Latency mean / p95 / p99",
            " / ".join(show(m[f"latency_{k}_ms"], "{:.1f}") for k in ("mean", "p95", "p99"))
            + " ms",
        ),
        ("Mean power", show(m["mean_power_w"], "{:.0f} W")),
        ("Energy efficiency", show(m["energy_efficiency_kbit_per_j"], "{:.0f} kbit/J")),
        ("Handovers / drops", f"{m['handovers']} / {m['dropped_connections']}"),
        ("Trajectory", engine.metrics.trajectory_sha256()[:16]),
    ]
    print(f"\nSimulated results after a {engine.config.warmup_s:g} s warm-up")
    for label, value in rows:
        print(f"  {label:<26}{value}")
    print(f"  {'Speed':<26}{engine.time_s / max(elapsed, 1e-9):.0f}x real time")


if __name__ == "__main__":
    sys.exit(main())
