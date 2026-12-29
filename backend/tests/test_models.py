"""Unit tests of individual models against hand-computed or published values."""

from __future__ import annotations

import numpy as np
import pytest

from backend.simulation.base_station import BSMode
from backend.simulation.channel import (
    PropagationModel,
    free_space_path_loss_db,
    line_of_sight,
    log_distance_path_loss_db,
    noise_power_w,
    shannon_capacity_bps,
    sinr_linear,
    spectral_efficiency,
)
from backend.simulation.config import AssociationConfig, CellClassConfig, DevicesConfig
from backend.simulation.energy import PowerModel
from backend.simulation.scheduler import schedule, water_fill
from backend.simulation.topology import build_topology, inside_any
from backend.simulation.units import db_to_linear, dbm_to_watt, watt_to_dbm
from backend.simulation.user_equipment import Devices, update_association

from .conftest import make_config

CONFIG = make_config()
RADIO = CONFIG.radio
MACRO, SMALL = CONFIG.topology.macro, CONFIG.topology.small


def test_unit_conversions() -> None:
    assert dbm_to_watt(30.0) == pytest.approx(1.0)
    assert watt_to_dbm(20.0) == pytest.approx(43.0103, abs=1e-4)


def test_free_space_path_loss_reference_value() -> None:
    # 20 log10(d_m) + 20 log10(f_GHz) + 32.45
    assert free_space_path_loss_db(100.0, 3.5) == pytest.approx(40 + 10.881 + 32.448, abs=0.01)


@pytest.mark.parametrize(
    ("cell", "los", "intercept", "slope"),
    [
        (MACRO, True, 28.0, 22.0),
        (MACRO, False, 32.4, 30.0),
        (SMALL, True, 32.4, 21.0),
        (SMALL, False, 32.4, 31.9),
    ],
)
@pytest.mark.parametrize("distance", [10.0, 150.0, 900.0])
def test_path_loss_matches_3gpp_tr_38901(
    cell: CellClassConfig, los: bool, intercept: float, slope: float, distance: float
) -> None:
    model = PropagationModel(RADIO, [cell])
    got = model.path_loss_db(np.array([[distance]]), np.array([[los]]), np.zeros((1, 1)))
    expected = intercept + slope * np.log10(distance) + 20 * np.log10(3.5)
    assert got[0, 0] == pytest.approx(expected, abs=0.1)


def test_path_loss_increases_with_distance_and_is_clamped_near_zero() -> None:
    loss = log_distance_path_loss_db(np.array([0.0, 1.0, 10.0, 100.0, 1000.0]), 3.5, 3.0)
    assert loss[0] == loss[1]
    np.testing.assert_allclose(np.diff(loss[1:]), 30.0)


def test_noise_power() -> None:
    # -174 dBm/Hz + 7 dB + 10 log10(98.28 MHz)
    assert watt_to_dbm(noise_power_w(RADIO)) == pytest.approx(-87.08, abs=0.01)


def test_sinr_hand_computed() -> None:
    received = np.array([[8.0, 2.0, 1.0], [8.0, 2.0, 1.0], [8.0, 2.0, 1.0]])
    serving = np.array([0, 1, -1])
    activity = np.array([1.0, 0.5, 0.0])
    external = np.array([0.0, 1.0, 0.0])
    got = sinr_linear(received, serving, activity, external, 1.0)
    np.testing.assert_allclose(got, [8 / (1 + 1), 2 / (8 + 1 + 1), 0])


def test_rate_never_exceeds_shannon_capacity() -> None:
    sinr = db_to_linear(np.linspace(-20, 60, 200))
    se = spectral_efficiency(sinr, RADIO)
    assert (se <= shannon_capacity_bps(1.0, sinr)).all()
    assert (np.diff(se) >= 0).all()
    assert se.max() <= RADIO.max_spectral_efficiency
    assert (se[sinr < db_to_linear(RADIO.min_sinr_db)] == 0).all()


def test_line_of_sight() -> None:
    buildings = np.array([[40.0, 40.0, 60.0, 60.0]])
    points = np.array([[0.0, 50.0], [0.0, 90.0], [50.0, 50.0], [30.0, 50.0]])
    sites = np.array([[100.0, 50.0], [0.0, 0.0]])
    los = line_of_sight(points, sites, buildings, np.zeros((2, 1), dtype=bool))
    # through the building / around it / from inside it / towards or away from it
    np.testing.assert_array_equal(los, [[False, True], [True, True], [False, False], [False, True]])
    assert line_of_sight(points, sites, buildings, np.ones((2, 1), dtype=bool)).all()


def test_shadowing_statistics_and_correlation() -> None:
    model = PropagationModel(RADIO, [MACRO])
    rng = np.random.default_rng(0)
    first = rng.normal(size=(200_000, 1))
    moved = np.full(len(first), MACRO.propagation.decorrelation_distance_m)
    second = model.advance_shadowing(first, moved, rng.normal(size=first.shape))
    assert second.std() == pytest.approx(1.0, abs=0.01)
    assert np.corrcoef(first[:, 0], second[:, 0])[0, 1] == pytest.approx(np.exp(-1), abs=0.01)
    still = model.advance_shadowing(first, np.zeros(len(first)), rng.normal(size=first.shape))
    np.testing.assert_array_equal(still, first)


def test_water_fill() -> None:
    ones = np.ones(3)
    np.testing.assert_allclose(water_fill(np.array([1.0, 5.0, 9.0]), ones, 9.0), [1, 4, 4])
    np.testing.assert_allclose(water_fill(np.array([1.0, 2.0, 3.0]), ones, 100.0), [1, 2, 3])
    np.testing.assert_allclose(
        water_fill(np.array([9.0, 9.0, 0.0]), np.array([1.0, 2.0, 5.0]), 6.0), [2, 4, 0]
    )


@pytest.mark.parametrize("policy", ["equal_resource", "equal_rate"])
def test_schedule_respects_every_capacity(policy: str) -> None:
    rng = np.random.default_rng(1)
    for _ in range(50):
        n = 60
        backlog = rng.exponential(5e6, n)
        serving = rng.integers(-1, 4, n)
        rate = rng.uniform(0, 2e6, n)
        prb = np.array([100.0, 50.0, 0.0, 273.0])
        backhaul = np.array([1e8, 5e6, 1e8, 0.0])
        result = schedule(backlog, serving, rate, rng.integers(0, 3, n), prb, backhaul, 1.0, policy)
        assert (result.served_bits <= backlog * (1 + 1e-9)).all()
        for site in range(4):
            on = serving == site
            assert result.prb[on].sum() <= prb[site] * (1 + 1e-9)
            assert result.served_bits[on].sum() <= backhaul[site] * (1 + 1e-9)
        assert (result.served_bits[serving < 0] == 0).all()


def test_priority_devices_are_served_first() -> None:
    result = schedule(
        backlog_bits=np.array([8.0, 100.0, 100.0]),
        serving=np.zeros(3, dtype=int),
        prb_rate_bps=np.ones(3),
        priority=np.array([0, 1, 1]),
        available_prb=np.array([10.0]),
        backhaul_bps=np.array([1e9]),
        dt=1.0,
    )
    np.testing.assert_allclose(result.served_bits, [8, 1, 1])


def test_power_model_matches_formula() -> None:
    model = PowerModel([MACRO] * 4)
    mode = np.array([BSMode.ACTIVE, BSMode.WAKING, BSMode.SLEEPING, BSMode.FAILED])
    power = model.power_w(mode, np.array([20.0, 0.0, 0.0, 0.0]))
    np.testing.assert_allclose(power, [100 + 30 + 4.7 * 20, 130, 75, 75])


def _one_device() -> Devices:
    classes = {"ue": {"count": 1, "on_rate_mbps": 1.0}}
    return Devices.create(DevicesConfig.model_validate({"classes": classes}), np.zeros((1, 2)))


def test_handover_needs_hysteresis_and_time_to_trigger() -> None:
    cfg = AssociationConfig(handover_hysteresis_db=3, time_to_trigger_s=2, reattach_delay_s=3)
    ue = _one_device()
    up, none = np.ones(2, dtype=bool), np.zeros(2, dtype=bool)

    def tick(rsrp: list[float], usable: np.ndarray = up, graceful: np.ndarray = none) -> int:
        update_association(ue, np.array([rsrp]), usable, graceful, np.zeros(2), cfg, 1.0)
        return int(ue.serving[0])

    assert tick([-80, -90]) == 0
    assert [tick([-80, -78]) for _ in range(5)] == [0] * 5  # better, but within hysteresis
    assert [tick([-80, -70]) for _ in range(2)] == [0, 0]
    assert tick([-80, -81]) == 0  # interruption restarts the timer
    assert [tick([-80, -70]) for _ in range(3)] == [0, 0, 1]
    # Abrupt loss: three seconds without service, then attachment to the other cell
    failed = np.array([True, False])
    assert [tick([-80, -70], usable=failed) for _ in range(4)] == [-1, -1, -1, 0]
    # Planned sleep: devices move over without losing service
    assert tick([-80, -70], usable=~failed, graceful=failed) == 1
    # No coverage at all
    assert tick([-130, -130]) == -1


@pytest.mark.parametrize("layout", ["hex", "grid", "random"])
@pytest.mark.parametrize("buildings", ["none", "random", "manhattan"])
def test_topology_layouts(layout: str, buildings: str) -> None:
    config = make_config(
        topology__layout=layout,
        topology__num_small=5,
        topology__buildings__layout=buildings,
        topology__buildings__count=6,
    ).topology
    topology = build_topology(config, np.random.default_rng(3))
    assert topology.sites.shape == (12, 2)
    assert ((topology.sites >= 0) & (topology.sites <= 1000)).all()
    assert topology.is_small.sum() == 5
    assert not inside_any(topology.free_points, topology.buildings).any()


def test_hex_layout_has_the_requested_spacing() -> None:
    topology = build_topology(CONFIG.topology, np.random.default_rng(0))
    np.testing.assert_allclose(topology.sites[0], [500, 500])
    np.testing.assert_allclose(np.hypot(*(topology.sites[1:] - topology.sites[0]).T), 350)
