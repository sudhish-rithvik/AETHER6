"""Ray-traced path loss with NVIDIA Sionna RT (optional: `uv sync --extra sionna`).

Builds the scene from the simulator's own layout: a flat ground and buildings as concrete boxes.
Runs on NVIDIA GPUs, on CPUs with LLVM, and on Apple GPUs. The last is not documented by Sionna;
it was tested here with version 2.2.1 on one Mac.
"""

from __future__ import annotations

import importlib.util
import tempfile
from pathlib import Path

import numpy as np

from backend.simulation.engine import SimulationEngine
from backend.simulation.loss_map import LossMap
from backend.simulation.topology import inside_any
from backend.simulation.units import FloatArray

BUILDING_HEIGHT_M = 20.0  # the simulator's buildings have no height; roof-mounted macros are higher
MAX_LOSS_DB = 200.0  # where no ray arrives
VARIANTS = ("cuda_ad_mono_polarized", "metal_ad_mono_polarized", "llvm_ad_mono_polarized")


def available() -> bool:
    return importlib.util.find_spec("sionna") is not None


def _box_ply(box: FloatArray, height: float) -> str:
    """A box whose faces share their corners. Sionna only finds edges to diffract at that way."""
    x0, y0, x1, y1 = box
    corners = [
        (x, y, z) for z in (0.0, height) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    ]
    quads = [(3, 2, 1, 0), (4, 5, 6, 7)]
    quads += [(i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4)]
    faces = [f for a, b, c, d in quads for f in ((a, b, c), (a, c, d))]
    lines = ["ply", "format ascii 1.0", f"element vertex {len(corners)}"]
    lines += [f"property float {axis}" for axis in "xyz"]
    lines += [f"element face {len(faces)}", "property list uchar int vertex_indices", "end_header"]
    lines += [" ".join(f"{v:.6f}" for v in c) for c in corners]
    lines += [f"3 {a} {b} {c}" for a, b, c in faces]
    return "\n".join(lines) + "\n"


def _scene_xml(width: float, height: float, buildings: int) -> str:
    def material(name: str, thickness: float) -> str:
        return (
            f'<bsdf type="itu-radio-material" id="{name}"><string name="type" value="{name}"/>'
            f'<float name="thickness" value="{thickness}"/></bsdf>'
        )

    margin = 100.0
    parts = [
        '<scene version="3.0.0">',
        material("concrete", 0.3),
        material("medium_dry_ground", 1.0),
        f'<shape type="rectangle" id="ground"><transform name="to_world">'
        f'<scale x="{width / 2 + margin}" y="{height / 2 + margin}"/>'
        f'<translate x="{width / 2}" y="{height / 2}"/></transform>'
        f'<ref id="medium_dry_ground" name="bsdf"/></shape>',
    ]
    for k in range(buildings):
        parts.append(
            f'<shape type="ply" id="building-{k}"><string name="filename" value="{k}.ply"/>'
            f'<boolean name="face_normals" value="true"/><ref id="concrete" name="bsdf"/></shape>'
        )
    return "\n".join([*parts, "</scene>"])


def trace(
    engine: SimulationEngine,
    cell_m: float = 10.0,
    max_depth: int = 5,
    rays: int = 10_000_000,
    seed: int = 1,
    building_height_m: float = BUILDING_HEIGHT_M,
) -> LossMap:
    """Mean path loss from every site to a grid at device height, for isotropic antennas."""
    if not available():
        raise ValueError("Sionna RT is not installed: uv sync --extra sionna")
    import mitsuba as mi

    variant = next(v for v in VARIANTS if v in mi.variants() and _works(v))
    mi.set_variant(variant)
    import sionna.rt as rt

    topo, bs = engine.topology, engine.stations
    height = engine.config.devices.height_m
    if (bs.height_m[topo.rooftop.any(axis=1)] <= building_height_m).any():
        raise ValueError("a roof-mounted station would be inside its building")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "scene.xml"
        for k, box in enumerate(topo.buildings):
            (Path(folder) / f"{k}.ply").write_text(_box_ply(box, building_height_m), "ascii")
        path.write_text(_scene_xml(topo.width_m, topo.height_m, len(topo.buildings)), "utf-8")
        scene = rt.load_scene(str(path), merge_shapes=False)
    scene.frequency = engine.config.radio.carrier_frequency_ghz * 1e9
    antenna = rt.PlanarArray(num_rows=1, num_cols=1, pattern="iso", polarization="V")
    scene.tx_array = scene.rx_array = antenna
    for name, (x, y), z in zip(bs.ids, bs.position, bs.height_m, strict=True):
        scene.add(rt.Transmitter(name, position=[float(x), float(y), float(z)]))
    result = rt.RadioMapSolver()(
        scene,
        center=[topo.width_m / 2, topo.height_m / 2, height],
        orientation=[0, 0, 0],
        size=[topo.width_m, topo.height_m],
        cell_size=[cell_m, cell_m],
        samples_per_tx=rays,
        max_depth=max_depth,
        diffuse_reflection=False,
        diffraction=True,
        refraction=False,
        seed=seed,
    )
    gain = np.asarray(result.path_gain, dtype=float)
    loss = np.minimum(-10 * np.log10(np.maximum(gain, 1e-30)), MAX_LOSS_DB)
    loss = fill_indoors(loss, topo.buildings, cell_m)
    source = f"Sionna RT {rt.__version__}, {variant}, depth {max_depth}, {rays} rays, seed {seed}"
    return LossMap(
        cell_m, loss, topo.sites, topo.buildings, engine.config.radio.carrier_frequency_ghz, source
    )


def fill_indoors(loss_db: FloatArray, buildings: FloatArray, cell_m: float) -> FloatArray:
    """Gives cells centred inside a building the loss of the nearest outdoor cell. No device is
    ever there, but positions in the street next to it are interpolated from these cells."""
    from scipy.ndimage import distance_transform_edt

    rows, columns = loss_db.shape[1:]
    x, y = np.meshgrid((np.arange(columns) + 0.5) * cell_m, (np.arange(rows) + 0.5) * cell_m)
    indoors = inside_any(np.column_stack([x.ravel(), y.ravel()]), buildings).reshape(rows, columns)
    if not indoors.any():
        return loss_db
    nearest = distance_transform_edt(indoors, return_distances=False, return_indices=True)
    return np.asarray(loss_db[:, nearest[0], nearest[1]])


def _works(variant: str) -> bool:
    import drjit as dr

    names = {"cuda": "CUDA", "metal": "Metal", "llvm": "LLVM"}
    backend = getattr(dr.JitBackend, names[variant.split("_")[0]], None)
    return backend is not None and bool(dr.has_backend(backend))
