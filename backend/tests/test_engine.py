"""Behaviour of the whole simulator, including the scientific checks of specification s.30."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from backend.simulation.base_station import BSMode
from backend.simulation.config import (
    BackhaulEvent,
    DegradationEvent,
    FailureEvent,
    SleepEvent,
    TrafficEvent,
    load_config,
)
from backend.simulation.engine import SimulationEngine

from .conftest import ROOT, make_config, steps

SCENARIOS = sorted((ROOT / "configs/scenarios").glob("*.yaml"))


def run(**overrides: Any) -> SimulationEngine:
    engine = SimulationEngine(make_config(**overrides))
    engine.run()
    return engine


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_invariants_hold_in_every_scenario(path: Any) -> None:
    """Conservation of data, capacity limits and bounds, checked on every tick."""
    engine = SimulationEngine(load_config(path))
    ue, bs = engine.devices, engine.stations
    arrived = served = lost = 0.0
    prb_rate_cap = engine.config.radio.max_spectral_efficiency * 1e3
    prb_rate_cap *= engine.config.radio.prb_bandwidth_khz
    captured: list[Any] = []
    original = engine.metrics.add
    engine.metrics.add = lambda t, d: (captured.append(t), original(t, d))[1]  # type: ignore
    while not engine.finished:
        engine.step()
        tick = captured.pop()
        arrived += tick.arrived_bits.sum()
        served += tick.served_bits.sum()
        lost += tick.lost_bits.sum()
        assert (ue.queue_bits >= 0).all()
        assert (ue.queue_bits <= ue.buffer_bits * (1 + 1e-9)).all()
        assert (tick.prb_utilisation <= 1 + 1e-9).all()
        assert (tick.available_prb <= engine.config.radio.num_prb).all()
        assert (tick.backhaul_utilisation <= 1 + 1e-9).all()
        on = tick.serving >= 0
        assert (bs.mode[tick.serving[on]] == BSMode.ACTIVE).all()
        assert (tick.served_bits[~on] == 0).all()
        per_site = np.bincount(tick.serving[on], tick.served_bits[on], minlength=len(bs))
        assert (per_site <= tick.available_prb * prb_rate_cap * tick.dt * (1 + 1e-9)).all()
        assert (per_site <= bs.available_backhaul_bps() * tick.dt * (1 + 1e-9)).all()
        assert np.isfinite(tick.power_w).all()
        area = [engine.topology.width_m, engine.topology.height_m]
        assert ((ue.position >= 0) & (ue.position <= area)).all()
    assert arrived == pytest.approx(served + lost + ue.queue_bits.sum(), rel=1e-9)


def test_same_seed_reproduces_the_run_and_other_seeds_do_not() -> None:
    digests = [run(seed=s).metrics.trajectory_sha256() for s in (1, 1, 2)]
    assert digests[0] == digests[1] != digests[2]


def test_received_power_falls_with_distance() -> None:
    engine = SimulationEngine(
        make_config(
            topology__num_macro=1,
            topology__buildings__layout="none",
            radio__shadowing_enabled=False,
        )
    )
    engine.devices.position[:] = np.column_stack([np.linspace(500, 1000, 150), np.full(150, 500)])
    power = engine._mean_received_power_w()[:, 0]
    assert (np.diff(power) < 0).all()


def test_interference_lowers_sinr_then_uses_up_capacity_then_cuts_throughput() -> None:
    event = {
        "type": "interference",
        "time_s": 0,
        "position": {"x_m": 500, "y_m": 500},
        "power_dbm": 46,
    }

    def pair(scale: float) -> list[SimulationEngine]:
        configs = [make_config(traffic__scale=scale, events=e) for e in ([], [event])]
        return [SimulationEngine(c) for c in configs]

    clean, noisy = pair(1)
    a, b = clean.step(), noisy.step()
    assert a is not None and b is not None
    assert (b.devices["sinr_db"] < a.devices["sinr_db"]).all()

    def result(engine: SimulationEngine) -> tuple[float, float]:
        engine.run()
        m = engine.metrics.summary()
        return m["throughput_mbps"], sum(m["utilisation_per_base_station"].values())

    light, heavy = [result(e) for e in (clean, noisy)], [result(e) for e in pair(4)]
    assert light[1][1] > 1.2 * light[0][1]  # spare capacity absorbs the damage at normal load
    assert heavy[1][0] < heavy[0][0]  # but not at saturation


def test_load_raises_latency_utilisation_and_loss() -> None:
    results = [run(traffic__scale=s, duration_s=120).metrics.summary() for s in (0.5, 1, 2, 4)]
    for key in ("latency_mean_ms", "packet_loss_ratio"):
        values = [r[key] for r in results]
        assert values[-1] > values[0], key
    load = [np.mean(list(r["utilisation_per_base_station"].values())) for r in results]
    assert (np.diff(load) > 0).all()
    # Throughput follows demand while there is room, and falls behind it at saturation
    assert results[0]["throughput_mbps"] == pytest.approx(
        results[0]["offered_traffic_mbps"], rel=0.02
    )
    assert results[-1]["throughput_mbps"] < 0.9 * results[-1]["offered_traffic_mbps"]


def test_failed_station_serves_nobody_and_devices_come_back(engine: SimulationEngine) -> None:
    steps(engine, 10)
    victims = engine.devices.serving == 0
    assert victims.any()
    engine.inject(FailureEvent(type="bs_failure", target="BS-001", time_s=10, duration_s=20))
    sample = engine.step()
    assert sample is not None
    assert not (engine.devices.serving == 0).any()
    assert (engine.devices.serving[victims] == -1).all()
    assert sample.base_stations["throughput_mbps"][0] == 0
    assert np.isnan(sample.base_stations["health_reading"][0])
    assert sample.network["failed_base_stations"] == [1]
    steps(engine, 10)
    assert (engine.devices.serving[victims] >= 0).mean() > 0.9
    steps(engine, 25)
    assert engine.stations.mode[0] == BSMode.ACTIVE
    assert (engine.devices.serving == 0).any()
    assert [e.type for e in engine.log] == [
        "event_started",
        "bs_failed",
        "event_ended",
        "bs_restored",
    ]


def test_degradation_weakens_the_station_before_it_fails(engine: SimulationEngine) -> None:
    engine.inject(
        DegradationEvent(type="bs_degradation", target="BS-002", time_s=0, time_to_failure_s=20)
    )
    steps(engine, 11)
    bs = engine.stations
    assert bs.health[1] == pytest.approx(0.5)
    assert bs.mode[1] == BSMode.ACTIVE
    assert bs.effective_tx_power_dbm(engine.config.health)[1] == pytest.approx(43 - 3)
    assert bs.available_prb(273, engine.config.health)[1] == pytest.approx(273 * 0.75)
    steps(engine, 10)
    assert bs.mode[1] == BSMode.FAILED


def test_overlapping_faults_need_every_repair(engine: SimulationEngine) -> None:
    for duration in (5, 15):
        engine.inject(
            FailureEvent(type="bs_failure", target="BS-001", time_s=0, duration_s=duration)
        )
    steps(engine, 10)
    assert engine.stations.mode[0] == BSMode.FAILED
    steps(engine, 6)
    assert engine.stations.mode[0] == BSMode.ACTIVE


def test_sleep_saves_energy_and_wake_up_takes_time(engine: SimulationEngine) -> None:
    steps(engine, 10)
    engine.sleep_station("BS-002")
    sample = engine.step()
    assert sample is not None
    assert sample.base_stations["power_w"][1] == 75 < sample.base_stations["power_w"][0]
    assert not (engine.devices.serving == 1).any()
    # Every device of the sleeping cell that had an alternative kept its service
    assert sample.network["dropped_connections"][0] == 0
    engine.wake_station("BS-002")
    steps(engine, 30)
    assert engine.stations.mode[1] == BSMode.WAKING
    engine.step()
    assert engine.stations.mode[1] == BSMode.ACTIVE


def test_scheduled_sleep_and_failure_while_sleeping(engine: SimulationEngine) -> None:
    engine.inject(SleepEvent(type="bs_sleep", target="BS-003", time_s=0, duration_s=5))
    engine.inject(FailureEvent(type="bs_failure", target="BS-003", time_s=2, duration_s=20))
    steps(engine, 10)
    assert engine.stations.mode[2] == BSMode.FAILED
    steps(engine, 15)
    assert engine.stations.mode[2] == BSMode.ACTIVE


def test_backhaul_limits_throughput(engine: SimulationEngine) -> None:
    engine.inject(
        BackhaulEvent(type="backhaul_degradation", target="BS-001", time_s=0, capacity_factor=0.005)
    )
    for _ in range(20):
        sample = engine.step()
        assert sample is not None
        assert sample.base_stations["throughput_mbps"][0] <= 5 * (1 + 1e-9)
    assert sample.base_stations["backhaul_utilisation"][0] == pytest.approx(1.0)


def test_traffic_event_only_affects_its_region(engine: SimulationEngine) -> None:
    event = TrafficEvent(
        type="traffic_scale", time_s=0, factor=5, center={"x_m": 500, "y_m": 500}, radius_m=200
    )
    engine.inject(event)
    engine.injector.step(0, engine.stations)
    points = np.array([[500.0, 500.0], [500.0, 699.0], [500.0, 701.0]])
    np.testing.assert_array_equal(engine.injector.traffic_multiplier(points), [5, 5, 1])


def test_controls_reject_unsafe_values(engine: SimulationEngine) -> None:
    for action in (
        lambda: engine.set_tx_power("BS-001", 60),
        lambda: engine.set_resource_fraction("BS-001", 1.5),
        lambda: engine.set_cell_offset("BS-001", 40),
        lambda: engine.sleep_station("BS-999"),
        lambda: engine.wake_station("BS-001"),
        lambda: engine.inject(FailureEvent(type="bs_failure", target="BS-999", time_s=0)),
    ):
        with pytest.raises(ValueError):
            action()


def test_controls_do_not_disturb_the_random_environment() -> None:
    """Needed for paired comparisons: only the network's response may differ."""
    plain, controlled = SimulationEngine(make_config()), SimulationEngine(make_config())
    controlled.sleep_station("BS-002")
    controlled.set_tx_power("BS-003", 35)
    for _ in range(60):
        a, b = plain.step(), controlled.step()
        assert a is not None and b is not None
        for column in ("x_m", "y_m", "offered_traffic_mbps"):
            np.testing.assert_array_equal(a.devices[column], b.devices[column])
        np.testing.assert_array_equal(plain.shadowing, controlled.shadowing)
    assert plain.metrics.trajectory_sha256() != controlled.metrics.trajectory_sha256()


def test_clone_is_exact_and_isolated() -> None:
    config = make_config(duration_s=80)
    reference, engine = SimulationEngine(config), SimulationEngine(config)
    steps(reference, 30)
    steps(engine, 30)
    twin = engine.clone()
    twin.sleep_station("BS-001")
    twin.inject(FailureEvent(type="bs_failure", target="BS-002", time_s=0))
    steps(twin, 20)
    exact = engine.clone()
    engine.run()
    reference.run()
    exact.run()
    # Whatever the first twin did, the original continues as if it had never existed
    assert engine.metrics.trajectory_sha256() == reference.metrics.trajectory_sha256()
    np.testing.assert_array_equal(exact.devices.queue_bits, engine.devices.queue_bits)
    np.testing.assert_array_equal(exact.devices.position, engine.devices.position)


def test_forgetful_clone_does_not_know_the_future() -> None:
    engine = SimulationEngine(make_config())
    engine.inject(
        DegradationEvent(type="bs_degradation", target="BS-001", time_s=0, time_to_failure_s=20)
    )
    engine.inject(FailureEvent(type="bs_failure", target="BS-002", time_s=20))
    steps(engine, 11)
    twin = engine.clone(reseed=1, forget_future=True)
    steps(engine, 20)
    steps(twin, 20)
    assert list(engine.stations.mode[:2]) == [BSMode.FAILED, BSMode.FAILED]
    assert list(twin.stations.mode[:2]) == [BSMode.ACTIVE, BSMode.ACTIVE]
    assert twin.stations.health[0] == pytest.approx(0.5)
    assert not np.array_equal(engine.devices.position, twin.devices.position)


def test_telemetry_interval_history_and_averaging() -> None:
    fine = SimulationEngine(make_config(telemetry__history_window_s=20))
    coarse = SimulationEngine(make_config(telemetry__interval_s=5, telemetry__history_window_s=20))
    fine.run()
    coarse.run()
    assert len(fine.telemetry.history) == 20
    assert len(coarse.telemetry.history) == 4
    assert coarse.telemetry.history[-1].time_s == 60
    recent = [s.network["throughput_mbps"][0] for s in fine.telemetry.history]
    assert coarse.telemetry.history[-1].network["throughput_mbps"][0] == pytest.approx(
        np.mean(recent[-5:])
    )


def test_telemetry_does_not_expose_ground_truth(engine: SimulationEngine) -> None:
    sample = engine.step()
    assert sample is not None
    observable = {*sample.network, *sample.base_stations, *sample.devices}
    assert not observable & {"true_health", "failed", "backhaul_capacity_factor"}
    assert not np.array_equal(sample.base_stations["health_reading"], engine.stations.health)


@pytest.mark.parametrize("mobility", ["random_waypoint", "gauss_markov"])
def test_mobility_respects_speed_limits_and_area(mobility: str) -> None:
    engine = SimulationEngine(make_config(devices__classes__mobile_ue__mobility=mobility))
    moving = engine.devices.class_index == 0
    static = engine.devices.class_index == 1
    start = engine.devices.position.copy()
    for _ in range(60):
        before = engine.devices.position.copy()
        engine.step()
        moved = np.hypot(*(engine.devices.position - before).T)
        assert (moved[moving] <= 14 + 1e-9).all()
        assert (engine.devices.position >= 0).all() and (engine.devices.position <= 1000).all()
    np.testing.assert_array_equal(engine.devices.position[static], start[static])
    assert np.hypot(*(engine.devices.position - start)[moving].T).mean() > 10


def test_offered_traffic_matches_configured_mean() -> None:
    engine = run(duration_s=600, devices__classes__mobile_ue__mobility="static")
    # 65 x 3 x 40/60 + 30 x 5 x 60/90 + 5 x 1 + 50 x 0.01 Mbps
    assert engine.metrics.summary()["offered_traffic_mbps"] == pytest.approx(235.5, rel=0.08)
