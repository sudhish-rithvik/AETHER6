"""Path loss from a precomputed map, for example from a ray tracer, instead of a formula."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .topology import Topology
from .units import FloatArray

FOLDER = Path("maps")  # relative to the working directory


@dataclass(frozen=True)
class LossMap:
    cell_m: float
    loss_db: FloatArray  # (sites, rows, columns); row 0 is at y = cell_m / 2
    sites: FloatArray  # (sites, 2)
    buildings: FloatArray  # (buildings, 4)
    frequency_ghz: float
    source: str  # what it was computed with

    def at(self, points: FloatArray) -> FloatArray:
        """Loss (points, sites), interpolated between the cell centres."""
        rows, columns = self.loss_db.shape[1:]
        x = np.clip(points[:, 0] / self.cell_m - 0.5, 0, columns - 1)
        y = np.clip(points[:, 1] / self.cell_m - 0.5, 0, rows - 1)
        i, j = np.minimum(y.astype(int), rows - 2), np.minimum(x.astype(int), columns - 2)
        u, v = y - i, x - j
        m = self.loss_db
        low = m[:, i, j] * (1 - v) + m[:, i, j + 1] * v
        high = m[:, i + 1, j] * (1 - v) + m[:, i + 1, j + 1] * v
        return np.asarray((low * (1 - u) + high * u).T)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            path, cell_m=self.cell_m, loss_db=self.loss_db.astype(np.float32), sites=self.sites,
            buildings=self.buildings, frequency_ghz=self.frequency_ghz, source=self.source,
        )  # fmt: skip


def load(name: str, folder: Path = FOLDER) -> LossMap:
    path = folder / f"{name}.npz"
    if not path.is_file():
        raise ValueError(f"there is no loss map {path}; create it with `aether6 ray-trace`")
    with np.load(path, allow_pickle=False) as data:
        return LossMap(
            float(data["cell_m"]), np.asarray(data["loss_db"], dtype=float),
            np.asarray(data["sites"]), np.asarray(data["buildings"]),
            float(data["frequency_ghz"]), str(data["source"]),
        )  # fmt: skip


def load_for(name: str, topology: Topology, frequency_ghz: float, folder: Path = FOLDER) -> LossMap:
    """The map, provided that it was made for exactly this layout and frequency."""
    found = load(name, folder)
    same = (
        found.sites.shape == topology.sites.shape
        and np.allclose(found.sites, topology.sites)
        and found.buildings.shape == topology.buildings.shape
        and np.allclose(found.buildings, topology.buildings)
        and np.isclose(found.frequency_ghz, frequency_ghz)
    )
    if not same:
        raise ValueError(f"loss map {name!r} was made for another layout, seed or frequency")
    return found
