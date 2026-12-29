"""Writes the simulated city as an OpenUSD text file, which Omniverse and other 3D tools can open.

Geometry and station states only. It is not a connection to a running Omniverse application, and not
the asset format of the Aerial Omniverse Digital Twin.
"""

from __future__ import annotations

from pathlib import Path

from backend.simulation.base_station import BSMode
from backend.simulation.engine import SimulationEngine

COLOURS = {
    BSMode.ACTIVE: (0.1, 0.6, 0.3),
    BSMode.SLEEPING: (0.3, 0.4, 0.8),
    BSMode.WAKING: (0.9, 0.7, 0.1),
    BSMode.FAILED: (0.8, 0.15, 0.15),
}


def _shape(
    kind: str,
    name: str,
    centre: tuple[float, float, float],
    size: tuple[float, float, float],
    colour: tuple[float, float, float],
    extra: str = "",
) -> str:
    fixed = (
        "double size = 1" if kind == "Cube" else "double height = 1\n        double radius = 0.5"
    )
    return f"""    def {kind} "{name}"
    {{
        {fixed}
        color3f[] primvars:displayColor = [{colour}]
        double3 xformOp:translate = {tuple(round(float(v), 4) for v in centre)}
        double3 xformOp:scale = {tuple(round(float(v), 4) for v in size)}
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]{extra}
    }}
"""


def export(engine: SimulationEngine, path: Path, building_height_m: float = 20.0) -> None:
    topo, bs, ue = engine.topology, engine.stations, engine.devices
    parts = [
        _shape("Cube", "Ground", (topo.width_m / 2, topo.height_m / 2, -0.5),
               (topo.width_m, topo.height_m, 1.0), (0.5, 0.5, 0.5))
    ]  # fmt: skip
    for k, (x0, y0, x1, y1) in enumerate(topo.buildings):
        parts.append(
            _shape("Cube", f"Building_{k}", ((x0 + x1) / 2, (y0 + y1) / 2, building_height_m / 2),
                   (x1 - x0, y1 - y0, building_height_m), (0.75, 0.72, 0.68))
        )  # fmt: skip
    for i, name in enumerate(bs.ids):
        mode, (x, y), z = BSMode(bs.mode[i]), bs.position[i], float(bs.height_m[i])
        state = (
            f'\n        custom string aether6:id = "{name}"'
            f'\n        custom string aether6:state = "{mode.name.lower()}"'
            f"\n        custom double aether6:txPowerDbm = {float(bs.tx_power_dbm[i]):g}"
        )
        parts.append(
            _shape("Cylinder", "Station_" + name.replace("-", "_"), (x, y, z / 2), (2.0, 2.0, z),
                   COLOURS[mode], state)
        )  # fmt: skip
    height = engine.config.devices.height_m
    parts += [
        _shape("Cube", f"Device_{k}", (x, y, height / 2), (1, 1, height), (0.95, 0.6, 0.1))
        for k, (x, y) in enumerate(ue.position)
    ]
    header = (
        '#usda 1.0\n(\n    defaultPrim = "Aether6"\n    metersPerUnit = 1\n    upAxis = "Z"\n'
        f'    doc = "Simulated network at {engine.time_s:g} s"\n)\n\ndef Xform "Aether6"\n{{\n'
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header + "\n".join(parts) + "}\n", encoding="utf-8")
