"""Placement of base stations, buildings and devices."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import DevicesConfig, TopologyConfig
from .units import BoolArray, FloatArray

FREE_POINT_POOL = 4096


@dataclass(frozen=True)
class Topology:
    width_m: float
    height_m: float
    sites: FloatArray  # (sites, 2)
    is_small: BoolArray
    buildings: FloatArray  # (buildings, 4)
    rooftop: BoolArray  # (sites, buildings)
    free_points: FloatArray  # outdoor locations used for placement and waypoints


def inside_any(points: FloatArray, buildings: FloatArray) -> BoolArray:
    if len(buildings) == 0:
        return np.zeros(len(points), dtype=bool)
    return np.asarray(_containment(points, buildings).any(axis=1))


def _containment(points: FloatArray, buildings: FloatArray) -> BoolArray:
    p = points[:, None, :]
    return np.asarray(((p >= buildings[None, :, :2]) & (p <= buildings[None, :, 2:])).all(-1))


def build_topology(config: TopologyConfig, rng: np.random.Generator) -> Topology:
    size = np.array([config.area_width_m, config.area_height_m])
    buildings = _buildings(config, rng)
    free = _free_points(size, buildings, rng)
    macro = _macro_sites(config, size, rng)
    if config.small_positions:
        small = np.array([[p.x_m, p.y_m] for p in config.small_positions])
    else:
        small = _separated(config.num_small, macro, config.min_separation_m, free, rng)
    sites = np.vstack([macro.reshape(-1, 2), small.reshape(-1, 2)])
    is_small = np.arange(len(sites)) >= config.num_macro
    return Topology(
        width_m=config.area_width_m,
        height_m=config.area_height_m,
        sites=sites,
        is_small=is_small,
        buildings=buildings,
        # Macro sites that coincide with a building are assumed to be mounted on its roof.
        rooftop=_containment(sites, buildings)
        if len(buildings)
        else np.zeros((len(sites), 0), dtype=bool),
        free_points=free,
    )


def _macro_sites(config: TopologyConfig, size: FloatArray, rng: np.random.Generator) -> FloatArray:
    n = config.num_macro
    if n == 0:
        return np.empty((0, 2))
    if config.layout == "explicit":
        return np.array([[p.x_m, p.y_m] for p in config.macro_positions])
    if config.layout == "random":
        pool = rng.uniform(0.05, 0.95, (FREE_POINT_POOL, 2)) * size
        return _separated(n, np.empty((0, 2)), config.min_separation_m, pool, rng)
    if config.layout == "grid":
        cols = int(np.ceil(np.sqrt(n)))
        rows = int(np.ceil(n / cols))
        index = np.arange(n)
        cells = np.column_stack([index % cols, index // cols])
        return np.asarray((cells + 0.5) / [cols, rows] * size)
    # Hexagonal lattice, filled outwards from the centre of the area
    reach = int(np.ceil(np.sqrt(n))) + 1
    q, r = np.meshgrid(np.arange(-reach, reach + 1), np.arange(-reach, reach + 1))
    axial = np.column_stack([q.ravel() + r.ravel() / 2, r.ravel() * np.sqrt(3) / 2])
    offsets = config.inter_site_distance_m * axial
    radius = np.round(np.hypot(*offsets.T), 6)
    angle = np.round(np.arctan2(offsets[:, 1], offsets[:, 0]), 6)
    order = np.lexsort((angle, radius))[:n]
    sites = size / 2 + offsets[order]
    if ((sites < 0) | (sites > size)).any():
        raise ValueError(
            f"{n} macro sites with {config.inter_site_distance_m} m spacing do not fit the area"
        )
    return np.asarray(sites)


def _separated(
    count: int, existing: FloatArray, separation: float, pool: FloatArray, rng: np.random.Generator
) -> FloatArray:
    """Pick `count` random pool points at least `separation` from each other and `existing`."""
    chosen: list[FloatArray] = []
    placed = list(existing)
    for candidate in rng.permutation(pool):
        if len(chosen) == count:
            break
        if all(np.hypot(*(candidate - p)) >= separation for p in placed):
            chosen.append(candidate)
            placed.append(candidate)
    if len(chosen) < count:
        raise ValueError("cannot place all base stations with the configured min_separation_m")
    return np.array(chosen).reshape(-1, 2)


def _buildings(config: TopologyConfig, rng: np.random.Generator) -> FloatArray:
    b = config.buildings
    size = np.array([config.area_width_m, config.area_height_m])
    if b.layout == "explicit":
        rows = [[x.x_min_m, x.y_min_m, x.x_max_m, x.y_max_m] for x in b.explicit]
        return np.array(rows, dtype=np.float64).reshape(-1, 4)
    if b.layout == "none" or b.count == 0:
        return np.empty((0, 4))
    if b.layout == "manhattan":
        pitch = size / b.count
        if (pitch <= b.street_width_m).any():
            raise ValueError("street_width_m leaves no room for manhattan blocks")
        i, j = np.meshgrid(np.arange(b.count), np.arange(b.count))
        low = np.column_stack([i.ravel(), j.ravel()]) * pitch + b.street_width_m / 2
        return np.hstack([low, low + pitch - b.street_width_m])
    extent = rng.uniform(b.min_size_m, b.max_size_m, (b.count, 2))
    if (extent >= size).any():
        raise ValueError("buildings are larger than the simulation area")
    low = rng.uniform(0, 1, (b.count, 2)) * (size - extent)
    return np.hstack([low, low + extent])


def _free_points(size: FloatArray, buildings: FloatArray, rng: np.random.Generator) -> FloatArray:
    points = rng.uniform(0, 1, (8 * FREE_POINT_POOL, 2)) * size
    points = points[~inside_any(points, buildings)][:FREE_POINT_POOL]
    if len(points) < 100:
        raise ValueError("buildings leave almost no outdoor space")
    return points


def place_devices(
    config: DevicesConfig, count: int, topology: Topology, rng: np.random.Generator
) -> FloatArray:
    """Uniform outdoor placement, with an optional share clustered around random hotspots."""
    free = topology.free_points
    positions = free[rng.integers(len(free), size=count)].copy()
    clustered = rng.uniform(size=count) < config.hotspot_fraction
    centres = free[rng.integers(len(free), size=config.num_hotspots)]
    offsets = rng.normal(0, config.hotspot_sigma_m, (count, 2))
    around = centres[rng.integers(config.num_hotspots, size=count)] + offsets
    around = np.clip(around, 0, [topology.width_m, topology.height_m])
    clustered &= ~inside_any(around, topology.buildings)
    positions[clustered] = around[clustered]
    return positions
