"""Aether6 command line."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .controllers.base import CONTROLLERS, ControlLoop, make_controller
from .controllers.variants import ALL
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
    run.add_argument("--controller", choices=CONTROLLERS, default="none")
    run.add_argument("--quiet", action="store_true", help="no live progress")
    run.set_defaults(handler=_run)

    compare = with_config("compare", "compare controllers on the same seeds")
    compare.add_argument(
        "--controllers", nargs="+", choices=ALL, default=["none", "reactive"],
        help="the first one is the reference",
    )  # fmt: skip
    compare.add_argument("--seeds", type=int, default=8, help="number of seeds, from --seed on")
    compare.add_argument("--jobs", type=int, default=0, help="processes (default: CPU cores - 2)")
    compare.add_argument("--out", type=Path, help="write all results to this JSON file")
    compare.set_defaults(handler=_compare)

    dataset = with_config("dataset", "simulate random faults and save a labelled dataset")
    dataset.add_argument("--runs", type=int, default=200)
    dataset.add_argument("--out", type=Path, default=Path("datasets/default"))
    dataset.add_argument("--jobs", type=int, default=0)
    dataset.set_defaults(handler=_dataset)

    train = commands.add_parser("train", help="train and compare the prediction models")
    train.add_argument("--dataset", type=Path, default=Path("datasets/default"))
    train.add_argument("--out", type=Path, default=Path("models/default"))
    train.add_argument("--seed", type=int, default=0)
    train.add_argument("--no-deep", action="store_true", help="leave out the recurrent models")
    train.set_defaults(handler=_train)

    twin = commands.add_parser("twin-accuracy", help="compare the twin's what-ifs with the truth")
    twin.add_argument("--configs", type=Path, default=Path("configs"))
    twin.add_argument("--seeds", type=int, default=8)
    twin.add_argument("--jobs", type=int, default=0)
    twin.add_argument("--out", type=Path, default=Path("reports/twin_accuracy.json"))
    twin.set_defaults(handler=_twin_accuracy)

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


def _dataset(args: argparse.Namespace) -> int:
    from .intelligence.datasets import generate

    config = _load(args)
    metadata = generate(config, args.runs, config.seed, args.out, args.jobs)
    print(f"Saved {len(metadata['runs'])} simulated runs to {args.out}")
    return 0


def _train(args: argparse.Namespace) -> int:
    from .intelligence.registry import save
    from .intelligence.training import train_all

    report, models = train_all(args.dataset, args.seed, False if args.no_deep else None)
    save(models, report, args.out)
    print(f"\nTest results on {report['runs']['test']} simulated runs the models never saw")
    print(f"\n{'Failure within 60 s':<24}{'PR-AUC':>8}{'found':>8}{'lead':>8}{'false/h':>9}")
    for name, r in report["failure"].items():
        e = r["events"]["all"]
        found, lead = f"{e['detected']}/{e['failures']}", e["median_lead_s"] or float("nan")
        false = e["false_alarms_per_station_hour"]
        print(f"  {name:<22}{r['pr_auc']:8.3f}{found:>8}{lead:6.0f} s{false:9.2f}")
    print(f"\n{'Radio load, mean error':<24}{'10 s':>8}{'30 s':>8}{'60 s':>8}")
    for name, r in report["load"].items():
        print(f"  {name:<22}" + "".join(f"{r[h]['mae']:8.3f}" for h in ("10s", "30s", "60s")))
    print(f"\n{'Anomaly detection':<24}{'ROC-AUC':>8}{'false':>8}")
    for name, r in report["anomaly"].items():
        print(f"  {name:<22}{r['roc_auc']:8.3f}{r['false_alarm_rate']:8.1%}")
    print(f"\nSaved to {args.out}")
    return 0


def _twin_accuracy(args: argparse.Namespace) -> int:
    from .experiments.twin_accuracy import published_test

    result = published_test(args.configs, range(1, args.seeds + 1), args.jobs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print("Simulated. Effect of an action on satisfied devices, in points; distance of the")
    print("chosen option from the best one; sync error between 0 and 1\n")
    print(f"{'':<38}{'error':>7}{'corr':>7}{'range':>7}{'twin':>8}{'nothing':>9}{'sync':>7}")
    for name, s in {"all with correct beliefs": result["summary"], **result["cases"]}.items():
        q, c = s["qos_satisfied_ratio"], s["choice"]
        corr = f"{q['correlation']:.2f}" if q["correlation"] is not None else "-"
        print(
            f"{name:<38}{100 * q['mean_absolute_error']:7.2f}{corr:>7}{q['inside_range']:7.0%}"
            f"{c['twin']:8.2f}{c['nothing']:9.2f}{s['sync']['error']:7.3f}"
        )
    print(f"\nSaved to {args.out}")
    return 0


def _compare(args: argparse.Namespace) -> int:
    from .experiments.compare import compare

    config = _load(args)
    if args.seeds < 1 or len(set(args.controllers)) != len(args.controllers):
        raise ValueError("--seeds must be positive and each controller may be named only once")
    result = compare(
        config, args.controllers, range(config.seed, config.seed + args.seeds), args.jobs
    )
    print(f"{config.name}: {args.seeds} seeds. All values are simulated.")
    for name, metrics in result["comparison"].items():
        print(f"\n{name}" + ("" if name == result["reference"] else " (difference, 95 % CI)"))
        for metric, entry in metrics.items():
            line = f"  {metric:<30}{entry['mean']:12.4f}"
            if d := entry.get("difference"):
                line += f"   {d['mean']:+.4f} [{d['low']:+.4f}, {d['high']:+.4f}]"
            print(line)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"\nSaved to {args.out}")
    return 0


def _run(args: argparse.Namespace) -> int:
    config = _load(args)
    engine = SimulationEngine(config)
    loop = ControlLoop(engine, make_controller(args.controller, config))
    recorder = None if args.no_save else RunRecorder(engine, args.out, args.format)
    print(
        f"{config.name}: {len(engine.stations)} base stations, {len(engine.devices)} devices, "
        f"{config.duration_s:g} s, seed {config.seed}, controller {args.controller}"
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
        while not engine.finished:
            sample = loop.step()
            if sample is not None:
                on_sample(sample)
    except KeyboardInterrupt:
        interrupted = True
        print("\nInterrupted: saving the completed part.", file=sys.stderr)
    elapsed = time.perf_counter() - start
    if recorder is not None:
        recorder.close(args.controller, loop.incidents, loop.actions)
    _print_summary(engine, elapsed)
    if args.controller != "none":
        print(f"  {'Incidents / actions':<26}{len(loop.incidents)} / {len(loop.actions)}")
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
