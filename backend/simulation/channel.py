"""Propagation, received power, SINR and link-rate models."""

from __future__ import annotations

import numpy as np

from .config import CellClassConfig, RadioConfig
from .units import (
    THERMAL_NOISE_DBM_PER_HZ,
    BoolArray,
    FloatArray,
    db_to_linear,
    dbm_to_watt,
)

SPEED_OF_LIGHT = 299_792_458.0


def free_space_path_loss_db(distance_m: FloatArray | float, frequency_ghz: float) -> FloatArray:
    distance = np.asarray(distance_m, dtype=np.float64)
    return np.asarray(20 * np.log10(4 * np.pi * distance * frequency_ghz * 1e9 / SPEED_OF_LIGHT))


def log_distance_path_loss_db(
    distance_m: FloatArray | float,
    frequency_ghz: float,
    exponent: FloatArray | float,
    offset_db: FloatArray | float = 0.0,
) -> FloatArray:
    """Mean path loss PL(d0) + 10 n log10(d/d0), with d0 = 1 m; closer distances are clamped."""
    distance = np.maximum(np.asarray(distance_m, dtype=np.float64), 1.0)
    intercept = free_space_path_loss_db(1.0, frequency_ghz) + offset_db
    return np.asarray(intercept + 10 * np.asarray(exponent) * np.log10(distance))


def line_of_sight(
    points: FloatArray, sites: FloatArray, buildings: FloatArray, rooftop: BoolArray
) -> BoolArray:
    """True where the 2D segment point-site crosses no building. Shape (points, sites).

    `buildings` holds (x_min, y_min, x_max, y_max) rows. `rooftop[s, k]` marks site s as mounted
    on building k, which then does not block that site. Uses the slab intersection test.
    """
    if len(buildings) == 0:
        return np.ones((len(points), len(sites)), dtype=bool)
    near, far = [], []
    for axis in (0, 1):
        origin = points[:, None, None, axis]
        delta = sites[None, :, None, axis] - origin
        delta = np.where(np.abs(delta) < 1e-9, 1e-9, delta)
        t1 = (buildings[None, None, :, axis] - origin) / delta
        t2 = (buildings[None, None, :, axis + 2] - origin) / delta
        near.append(np.minimum(t1, t2))
        far.append(np.maximum(t1, t2))
    enter, leave = np.maximum(*near), np.minimum(*far)
    blocked = (enter < leave) & (leave > 0) & (enter < 1) & ~rooftop[None, :, :]
    return np.asarray(~blocked.any(axis=-1))


def distance_3d(points: FloatArray, sites: FloatArray, height_difference: FloatArray) -> FloatArray:
    delta = points[:, None, :] - sites[None, :, :]
    return np.sqrt((delta**2).sum(axis=-1) + height_difference[None, :] ** 2)


class PropagationModel:
    """Maps geometry to path loss for a fixed set of sites of mixed cell classes."""

    def __init__(self, radio: RadioConfig, classes: list[CellClassConfig]) -> None:
        self.radio = radio
        params = [c.propagation for c in classes]
        self.los_exponent = np.array([p.los_exponent for p in params])
        self.nlos_exponent = np.array([p.nlos_exponent for p in params])
        self.los_offset = np.array([p.los_offset_db for p in params])
        self.nlos_offset = np.array([p.nlos_offset_db for p in params])
        self.los_sigma = np.array([p.los_shadowing_db for p in params])
        self.nlos_sigma = np.array([p.nlos_shadowing_db for p in params])
        self.decorrelation = np.array([p.decorrelation_distance_m for p in params])

    def path_loss_db(
        self, distance_m: FloatArray, los: BoolArray, shadowing: FloatArray
    ) -> FloatArray:
        """`shadowing` is a standard normal field; it is scaled by the LOS or NLOS sigma."""
        exponent = np.where(los, self.los_exponent, self.nlos_exponent)
        offset = np.where(los, self.los_offset, self.nlos_offset)
        mean = log_distance_path_loss_db(
            distance_m, self.radio.carrier_frequency_ghz, exponent, offset
        )
        if not self.radio.shadowing_enabled:
            return mean
        return np.asarray(mean + np.where(los, self.los_sigma, self.nlos_sigma) * shadowing)

    def advance_shadowing(
        self, shadowing: FloatArray, moved_m: FloatArray, innovation: FloatArray
    ) -> FloatArray:
        """AR(1) update whose autocorrelation is exp(-distance moved / decorrelation distance)."""
        rho = np.exp(-moved_m[:, None] / self.decorrelation[None, :])
        return np.asarray(rho * shadowing + np.sqrt(1 - rho**2) * innovation)


def noise_power_w(radio: RadioConfig) -> float:
    density = THERMAL_NOISE_DBM_PER_HZ + radio.noise_figure_db
    return float(dbm_to_watt(density) * radio.occupied_bandwidth_hz)


def sinr_linear(
    received_w: FloatArray,
    serving: np.ndarray,
    activity: FloatArray,
    external_interference_w: FloatArray,
    noise_w: float,
    interference_enabled: bool = True,
) -> FloatArray:
    """SINR of each device towards its serving site (0 if unattached, serving = -1).

    All terms are linear watts over the occupied bandwidth. Each interfering site is weighted by
    the fraction of power it radiates (`activity`), i.e. by its load.
    """
    attached = serving >= 0
    rows = np.arange(len(received_w))
    signal = received_w[rows, np.maximum(serving, 0)]
    interference = external_interference_w.copy()
    if interference_enabled:
        weighted = received_w * activity[None, :]
        weighted[rows[attached], serving[attached]] = 0.0
        interference += weighted.sum(axis=1)
    return np.where(attached, signal / (interference + noise_w), 0.0)


def shannon_capacity_bps(bandwidth_hz: float, sinr: FloatArray | float) -> FloatArray:
    """Theoretical upper bound. Simulated throughput uses `spectral_efficiency` instead."""
    return np.asarray(bandwidth_hz * np.log2(1 + np.asarray(sinr)))


def spectral_efficiency(sinr: FloatArray, radio: RadioConfig) -> FloatArray:
    """Attenuated, truncated Shannon bound in bit/s/Hz, net of signalling overhead."""
    se = np.minimum(radio.shannon_attenuation * np.log2(1 + sinr), radio.max_spectral_efficiency)
    se = np.where(sinr >= db_to_linear(radio.min_sinr_db), se, 0.0)
    return np.asarray(se * (1 - radio.signalling_overhead))
