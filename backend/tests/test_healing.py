"""Incident detection, reactive controller, recovery metrics and paired comparison."""

from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from backend.cli import main
from backend.controllers.base import Action, ControlLoop, Incident, Observation, make_controller
from backend.controllers.incidents import IncidentDetector, Thresholds
from backend.controllers.reactive import DRAIN_DB, ReactiveController
from backend.experiments.compare import compare, paired_difference
from backend.experiments.recovery import analyse
from backend.simulation.config import load_config
from backend.simulation.engine import SimulationEngine
from backend.simulation.failure_injection import LogEntry

from .conftest import ROOT, make_config, steps


def loop(**overrides: Any) -> ControlLoop:
    config = make_config(**overrides)
    return ControlLoop(SimulationEngine(config), ReactiveController(config))


def run(control: ControlLoop, count: int) -> None:
    for _ in range(count):
        control.step()


def event(kind: str, target: str | None = "BS-001", **values: Any) -> dict[str, Any]:
    named = {"target": target} if target else {}
    return {"type": kind, "time_s": 10, **named, **values}


# --- backhaul relay ---------------------------------------------------------------------------


def test_relay_moves_capacity_and_never_creates_it(engine: SimulationEngine) -> None:
    bs = engine.stations
    bs.backhaul_factor[0] = 0.0
    engine.relay_backhaul("BS-001", "BS-002")
    capacity = bs.available_backhaul_bps()
    assert capacity[0] == 300e6
    assert capacity[0] + capacity[1] == bs.backhaul_capacity_bps[1]
    bs.backhaul_factor[1] = 0.2  # a weak neighbour gives at most half of what it has
    assert bs.available_backhaul_bps()[:2] == pytest.approx([100e6, 100e6])
    assert bs.total_backhaul_delay_s()[0] == pytest.approx(0.004)
    for wrong in (("BS-001", "BS-001"), ("BS-002", "BS-003"), ("BS-003", "BS-001")):
        with pytest.raises(ValueError):
            engine.relay_backhaul(*wrong)
    engine.sleep_station("BS-002")
    assert bs.available_backhaul_bps()[0] == 0
    engine.relay_backhaul("BS-001", None)
    assert bs.available_backhaul_bps()[1] == pytest.approx(200e6)


# --- detection --------------------------------------------------------------------------------


def table(**columns: Any) -> dict[str, Any]:
    base = {
        "state": ["active"],
        "backhaul_capacity_mbps": 1000.0,
        "health_reading": 1.0,
        "resource_utilisation": 0.3,
    }
    return {k: v if k == "state" else np.array([v]) for k, v in {**base, **columns}.items()}


def test_incident_needs_confirmation_and_clears_with_hysteresis() -> None:
    t = Thresholds(load_confirm=3, load_clear=2)
    detector = IncidentDetector(["A"], [1000.0], t)
    loads = [0.95, 0.95, 0.5, 0.95, 0.95, 0.95, 0.7, 0.7, 0.5, 0.7, 0.5, 0.5]
    for time_s, load in enumerate(loads):
        detector.update(time_s, table(resource_utilisation=load))
    [incident] = detector.incidents
    assert (incident.kind, incident.opened_s, incident.closed_s) == ("congestion", 5, 11)


def test_silent_sensor_is_not_a_reading() -> None:
    detector = IncidentDetector(["A"], [1000.0], Thresholds())
    for time_s in range(20):
        detector.update(time_s, table(health_reading=np.nan))
    assert detector.incidents == []


# --- controller -------------------------------------------------------------------------------


def test_controller_sees_no_ground_truth() -> None:
    assert "ground_truth" not in {f.name for f in fields(Observation)}
    config = make_config()
    sample = SimulationEngine(config).step()
    assert sample is not None
    assert not {"true_health", "failed"} & set(sample.base_stations)


def test_quiet_network_is_left_alone() -> None:
    control = loop()
    run(control, 60)
    assert control.actions == [] and control.incidents == []
    plain = SimulationEngine(make_config())
    steps(plain, 60)
    assert plain.metrics.trajectory_sha256() == control.engine.metrics.trajectory_sha256()


def test_backhaul_fault_is_relayed_and_undone() -> None:
    control = loop(events=[event("backhaul_degradation", capacity_factor=0.0, duration_s=20)])
    run(control, 20)
    assert control.engine.stations.relay_via[0] >= 0
    sample = control.step()
    assert sample is not None and sample.network["availability"] == [1.0]
    run(control, 30)
    assert control.engine.stations.relay_via[0] == -1
    assert all(a.outcome == "applied" and a.reason for a in control.actions)


def test_without_relay_devices_are_moved_away() -> None:
    control = loop(
        topology__macro__relay_capacity_mbps=0,
        events=[event("backhaul_degradation", capacity_factor=0.0)],
    )
    run(control, 10)
    before = int((control.engine.devices.serving == 0).sum())
    run(control, 10)
    assert control.engine.stations.cell_offset_db[0] == DRAIN_DB
    # The bias is limited to 24 dB, so devices right next to the station stay
    assert int((control.engine.devices.serving == 0).sum()) < 0.2 * before


def test_failing_station_is_emptied_before_it_fails() -> None:
    fault = event("bs_degradation", time_to_failure_s=40)
    control = loop(events=[fault])
    plain = SimulationEngine(make_config(events=[fault]))
    run(control, 60)
    steps(plain, 60)
    assert plain.metrics.drops > 0
    assert control.engine.metrics.drops == 0


def test_power_is_raised_only_for_a_coverage_hole_and_restored() -> None:
    dense = loop(events=[event("bs_failure")])
    run(dense, 60)
    assert [i.kind for i in dense.incidents] == ["outage"]
    assert dense.actions == []

    config = load_config(ROOT / "configs/scenarios/11_sparse_outage.yaml", {"seed": 1})
    sparse = ControlLoop(SimulationEngine(config), ReactiveController(config))
    run(sparse, 300)
    assert (sparse.engine.stations.tx_power_dbm == 46).sum() == 3
    run(sparse, 200)
    assert (sparse.engine.stations.tx_power_dbm == 43).all()


def test_sleeping_neighbour_is_woken_once() -> None:
    control = loop(events=[event("bs_failure")])
    control.engine.sleep_station("BS-002")
    run(control, 60)
    assert [(a.kind, a.station, a.outcome) for a in control.actions] == [
        ("wake", "BS-002", "applied")
    ]


def test_refused_action_is_recorded_not_raised(engine: SimulationEngine) -> None:
    class Stubborn:
        name = "stubborn"
        incidents: list[Incident] = []  # noqa: RUF012

        def decide(self, observation: Observation) -> list[Action]:
            return [Action("wake", "BS-001", None, "test")]

    control = ControlLoop(engine, Stubborn())
    control.step()
    assert control.actions[0].outcome == "refused: BS-001 is not sleeping"


def test_unknown_controller_is_rejected() -> None:
    with pytest.raises(ValueError, match="choose from none, reactive"):
        make_controller("magic", make_config())


# --- evaluation -------------------------------------------------------------------------------


def test_recovery_metrics_by_hand() -> None:
    time_s = list(range(1, 101))
    quality = [1.0] * 40 + [0.6] * 20 + [1.0] * 40  # bad during (40, 60]
    log = [LogEntry(40, "bs_failed", "A", "bs_failure"), LogEntry(90, "bs_restored", "A")]
    seen = [Incident(1, "outage", "A", 42, ""), Incident(2, "outage", "B", 41, "")]
    [r] = analyse(time_s, quality, log, seen)
    assert (r.detection_s, r.recovery_s, r.end_s) == (2, 20, 90)
    assert r.lost_quality_s == pytest.approx(8.0)
    [unrecovered] = analyse(time_s, [1.0] * 40 + [0.6] * 60, log, [])
    assert unrecovered.recovery_s is None and unrecovered.detection_s is None
    [unaffected] = analyse(time_s, [1.0] * 100, log, [])
    assert unaffected.recovery_s == 0


def test_paired_difference_matches_textbook_interval() -> None:
    d = paired_difference([2, 4, 6], [1, 2, 3])
    assert d.mean == pytest.approx(2)
    assert d.high - d.mean == pytest.approx(4.302653 * 1 / 3**0.5, rel=1e-5)


def test_comparison_is_paired_and_independent_of_parallelism() -> None:
    config = make_config(events=[event("backhaul_degradation", capacity_factor=0.0)])
    serial = compare(config, ["none", "reactive"], [1, 2], jobs=1)
    parallel = compare(config, ["none", "reactive"], [1, 2], jobs=2)
    for run in serial["runs"] + parallel["runs"]:
        assert run.pop("computing")["total_s"] >= 0  # the only thing that depends on the machine
    assert serial == parallel
    difference = serial["comparison"]["reactive"]["availability"]["difference"]
    assert difference["mean"] > 0.05 and difference["seeds"] == 2


def test_command_line_saves_incidents_and_actions(tmp_path: Path) -> None:
    scenario = str(ROOT / "configs/scenarios/04_backhaul_failure.yaml")
    args = ["run", "--config", scenario, "--duration", "200", "--quiet"]
    assert main([*args, "--controller", "reactive", "--out", str(tmp_path)]) == 0
    [folder] = tmp_path.iterdir()
    assert json.loads((folder / "summary.json").read_text())["controller"] == "reactive"
    [action] = (folder / "actions.jsonl").read_text().splitlines()
    assert json.loads(action)["kind"] == "relay_backhaul"
    assert len((folder / "incidents.jsonl").read_text().splitlines()) == 1
