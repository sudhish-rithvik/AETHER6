"""Base station state, stored as one array per attribute."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

import numpy as np

from .config import CellClassConfig, HealthConfig
from .units import BoolArray, FloatArray, IntArray


class BSMode(IntEnum):
    ACTIVE = 0
    SLEEPING = 1
    WAKING = 2
    FAILED = 3


@dataclass
class BaseStations:
    ids: list[str]
    position: FloatArray
    is_small: BoolArray
    mode: IntArray
    wake_remaining_s: FloatArray
    tx_power_dbm: FloatArray  # configured power, before any health-related loss
    resource_fraction: FloatArray  # share of PRBs a controller allows the station to use
    cell_offset_db: FloatArray  # handover bias
    health: FloatArray  # ground truth in [0, 1]; telemetry only exposes a noisy reading
    sensed_health: FloatArray  # what an ideal, noise-free sensor would show
    backhaul_factor: FloatArray
    relay_via: IntArray  # neighbour that carries this station's backhaul traffic, or -1
    activity: FloatArray  # radiated fraction of transmit power during the last tick
    # Static parameters
    antenna_gain_dbi: FloatArray
    min_tx_power_dbm: FloatArray
    max_tx_power_dbm: FloatArray
    height_m: FloatArray
    backhaul_capacity_bps: FloatArray
    backhaul_delay_s: FloatArray
    relay_capacity_bps: FloatArray
    wake_delay_s: FloatArray

    @classmethod
    def create(
        cls,
        ids: list[str],
        position: FloatArray,
        is_small: BoolArray,
        classes: list[CellClassConfig],
    ) -> BaseStations:
        n = len(ids)

        def values(name: str) -> FloatArray:
            return np.array([getattr(c, name) for c in classes], dtype=np.float64)

        return cls(
            ids=ids,
            position=position,
            is_small=is_small,
            mode=np.full(n, BSMode.ACTIVE, dtype=np.int64),
            wake_remaining_s=np.zeros(n),
            tx_power_dbm=values("tx_power_dbm"),
            resource_fraction=np.ones(n),
            cell_offset_db=np.zeros(n),
            health=np.ones(n),
            sensed_health=np.ones(n),
            backhaul_factor=np.ones(n),
            relay_via=np.full(n, -1, dtype=np.int64),
            activity=np.zeros(n),
            antenna_gain_dbi=values("antenna_gain_dbi"),
            min_tx_power_dbm=values("min_tx_power_dbm"),
            max_tx_power_dbm=values("max_tx_power_dbm"),
            height_m=values("height_m"),
            backhaul_capacity_bps=values("backhaul_capacity_mbps") * 1e6,
            backhaul_delay_s=values("backhaul_delay_ms") / 1e3,
            relay_capacity_bps=values("relay_capacity_mbps") * 1e6,
            wake_delay_s=values("wake_delay_s"),
        )

    def __len__(self) -> int:
        return len(self.ids)

    @property
    def active(self) -> BoolArray:
        return np.asarray(self.mode == BSMode.ACTIVE)

    def effective_tx_power_dbm(self, health: HealthConfig) -> FloatArray:
        return self.tx_power_dbm - health.max_power_loss_db * (1 - self.health)

    def available_prb(self, num_prb: int, health: HealthConfig) -> FloatArray:
        loss = health.max_resource_loss * (1 - self.health)
        return np.where(self.active, num_prb * self.resource_fraction * (1 - loss), 0.0)

    def own_backhaul_bps(self) -> FloatArray:
        return self.backhaul_capacity_bps * self.backhaul_factor

    def available_backhaul_bps(self) -> FloatArray:
        """Usable capacity to the core, after relaying.

        A relayed station gets a fixed reservation of at most half of what its neighbour has left,
        and the neighbour loses exactly that much, so capacity is never counted twice.
        """
        capacity = self.own_backhaul_bps()
        for site in np.flatnonzero(self.relay_via >= 0):
            via = self.relay_via[site]
            usable = self.active[via] and self.relay_via[via] < 0
            share = min(self.relay_capacity_bps[site], 0.5 * capacity[via]) if usable else 0.0
            capacity[site] = share
            capacity[via] -= share
        return capacity

    def total_backhaul_delay_s(self) -> FloatArray:
        relayed = self.relay_via >= 0
        extra = np.where(relayed, self.backhaul_delay_s[np.maximum(self.relay_via, 0)], 0.0)
        return self.backhaul_delay_s + extra
