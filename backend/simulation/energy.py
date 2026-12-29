"""Base station power model: P = P_static + alpha * P_tx_radiated + P_processing."""

from __future__ import annotations

import numpy as np

from .base_station import BSMode
from .config import CellClassConfig
from .units import FloatArray, IntArray


class PowerModel:
    def __init__(self, classes: list[CellClassConfig]) -> None:
        self.awake = np.array(
            [c.power.static_power_w + c.power.processing_power_w for c in classes]
        )
        self.slope = np.array([c.power.amplifier_slope for c in classes])
        self.sleep = np.array([c.power.sleep_power_w for c in classes])
        self.failed = np.array([c.power.failed_power_w for c in classes])

    def power_w(self, mode: IntArray, radiated_w: FloatArray) -> FloatArray:
        """A waking station draws its full idle power although it does not serve anyone yet."""
        return np.select(
            [mode == BSMode.ACTIVE, mode == BSMode.WAKING, mode == BSMode.SLEEPING],
            [self.awake + self.slope * radiated_w, self.awake, self.sleep],
            default=self.failed,
        )


def energy_efficiency_bit_per_joule(delivered_bits: float, energy_j: float) -> float:
    return delivered_bits / energy_j if energy_j > 0 else 0.0
