"""On/off packet traffic with a configurable daily profile."""

from __future__ import annotations

import numpy as np

from .config import TrafficConfig
from .units import FloatArray
from .user_equipment import Devices


def initialise_traffic(devices: Devices, rng: np.random.Generator) -> None:
    """Start each source in the stationary distribution of its on/off process."""
    duty = devices.mean_on_s / (devices.mean_on_s + devices.mean_off_s)
    devices.traffic_on = rng.uniform(size=len(devices)) < duty


def profile_factor(config: TrafficConfig, time_s: float) -> float:
    phase = 2 * np.pi * time_s / config.daily_period_s
    return float(config.scale * (1 + config.daily_amplitude * np.sin(phase)))


def generate_arrivals(
    devices: Devices, multiplier: FloatArray, rng: np.random.Generator, dt: float
) -> FloatArray:
    """Bits arriving for each device this tick; packet counts are Poisson while a source is on."""
    draw = rng.uniform(size=len(devices))
    with np.errstate(divide="ignore"):
        leave_on = np.where(devices.mean_off_s > 0, 1 - np.exp(-dt / devices.mean_on_s), 0.0)
        leave_off = 1 - np.exp(-dt / devices.mean_off_s)
    on = devices.traffic_on
    devices.traffic_on = np.where(on, draw >= leave_on, draw < leave_off)
    mean_packets = devices.on_rate_bps * multiplier * dt / devices.packet_bits
    # Drawn for every device, on or off, so that sources do not disturb one another
    packets = rng.poisson(mean_packets)
    return np.asarray(np.where(devices.traffic_on, packets, 0) * devices.packet_bits)
