"""Loss maps, exports and compute backends. Ray tracing itself runs only if Sionna is installed."""

import importlib.util

import numpy as np
import pytest

from backend import compute
from backend.cli import main
from backend.digital_twin.state_manager import StateManager
from backend.integrations import sionna_rt, usd
from backend.simulation.channel import distance_3d, free_space_path_loss_db
from backend.simulation.engine import SimulationEngine
from backend.simulation.loss_map import LossMap
from backend.tests.conftest import make_config


def formula_map(engine, cell_m=10.0):
    topo = engine.topology
    x = np.arange(cell_m / 2, topo.width_m, cell_m)
    y = np.arange(cell_m / 2, topo.height_m, cell_m)
    points = np.stack(np.meshgrid(x, y), -1).reshape(-1, 2)
    loss = engine._path_loss_db(points, np.zeros((len(points), len(topo.sites))))
    return LossMap(cell_m, loss.T.reshape(-1, len(y), len(x)), topo.sites, topo.buildings,
                   engine.config.radio.carrier_frequency_ghz, "formula")  # fmt: skip


@pytest.fixture
def maps(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path / "maps"


def test_interpolation_is_exact_on_a_plane():
    y, x = np.mgrid[5:100:10, 5:200:10]
    plane = LossMap(10, (80 + 0.1 * x + 0.3 * y)[None], np.zeros((1, 2)), np.zeros((0, 4)), 3.5, "")
    points = np.array([[17.0, 31.0], [150.5, 62.0], [5.0, 5.0]])
    assert plane.at(points)[:, 0] == pytest.approx(80 + points @ [0.1, 0.3])
    assert np.isfinite(plane.at(np.array([[0.0, 0.0], [200.0, 100.0]]))).all()


def test_a_map_of_the_formula_gives_nearly_the_same_network(maps):
    plain = make_config(radio={"shadowing_enabled": False})
    formula_map(SimulationEngine(plain), 5).save(maps / "same.npz")
    mapped = make_config(radio={"shadowing_enabled": False, "loss_map": "same"})
    a, b = SimulationEngine(plain), SimulationEngine(mapped)
    a.run(), b.run()
    first, second = a.metrics.summary(), b.metrics.summary()
    assert second["mean_power_w"] == pytest.approx(first["mean_power_w"], rel=0.01)
    assert second["handovers"] == pytest.approx(first["handovers"], abs=3)


def test_a_map_is_refused_for_another_layout(maps):
    formula_map(SimulationEngine(make_config())).save(maps / "one.npz")
    with pytest.raises(ValueError, match="another layout"):
        SimulationEngine(make_config(radio={"loss_map": "one", "carrier_frequency_ghz": 3.6}))
    with pytest.raises(ValueError, match="no loss map"):
        SimulationEngine(make_config(radio={"loss_map": "missing"}))
    with pytest.raises(ValueError, match="pattern"):
        make_config(radio={"loss_map": "../secret"})


def test_the_twin_is_not_given_the_map(maps):
    formula_map(SimulationEngine(make_config())).save(maps / "one.npz")
    config = make_config(radio={"loss_map": "one"})
    engine = SimulationEngine(config)
    assert engine.loss_map is not None and engine.clone().loss_map is engine.loss_map
    assert StateManager(config, 1).engine.loss_map is None


def test_building_mesh_is_closed_and_points_outwards():
    lines = sionna_rt._box_ply(np.array([0, 0, 10, 20]), 5).splitlines()
    start = lines.index("end_header") + 1
    corners = np.array([[float(v) for v in line.split()] for line in lines[start : start + 8]])
    faces = [tuple(int(v) for v in line.split()[1:]) for line in lines[start + 8 :]]
    edges = [(f[i], f[(i + 1) % 3]) for f in faces for i in range(3)]
    assert len(set(edges)) == 36 and all((b, a) in edges for a, b in edges)
    volume = sum(np.dot(corners[a], np.cross(corners[b], corners[c])) for a, b, c in faces) / 6
    assert volume == pytest.approx(1000)


def test_walls_do_not_leak_into_the_street():
    loss = np.full((1, 4, 4), 90.0)
    loss[0, 1:3, 1:3] = 200.0  # inside the building
    filled = sionna_rt.fill_indoors(loss, np.array([[10.0, 10.0, 30.0, 30.0]]), 10.0)
    assert (filled == 90.0).all()


def test_usd_export(tmp_path):
    engine = SimulationEngine(make_config())
    engine.sleep_station("BS-001")
    usd.export(engine, tmp_path / "city.usda")
    text = (tmp_path / "city.usda").read_text()
    assert text.startswith("#usda 1.0\n") and text.count("{") == text.count("}")
    assert text.count('def Cylinder "Station_') == len(engine.stations)
    assert 'aether6:state = "sleeping"' in text
    if importlib.util.find_spec("pxr"):
        from pxr import Usd

        assert Usd.Stage.Open(str(tmp_path / "city.usda")).GetDefaultPrim().GetName() == "Aether6"


def test_compute_backends(capsys):
    assert {b.kind for b in compute.backends()} == set(compute.KINDS)
    assert compute.select("cpu") == "cpu" and compute.select("auto") in compute.KINDS
    for wrong in ("remote", "tpu"):
        with pytest.raises(ValueError):
            compute.select(wrong)
    assert main(["compute"]) == 0 and "cpu" in capsys.readouterr().out


@pytest.mark.skipif(not sionna_rt.available(), reason="Sionna RT is not installed")
def test_ray_tracing_matches_free_space():
    config = make_config(topology={"buildings": {"layout": "none"}})
    engine = SimulationEngine(config)
    traced = sionna_rt.trace(engine, rays=1_000_000)
    x = np.arange(traced.cell_m / 2, engine.topology.width_m, traced.cell_m)
    y = np.arange(traced.cell_m / 2, engine.topology.height_m, traced.cell_m)
    points = np.stack(np.meshgrid(x, y), -1).reshape(-1, 2)
    bs = engine.stations
    distance = distance_3d(points, bs.position, bs.height_m - config.devices.height_m)
    free = free_space_path_loss_db(distance, config.radio.carrier_frequency_ghz)
    # The ground reflection adds or takes some dB from place to place
    assert abs(np.median(traced.at(points) - free)) < 3
