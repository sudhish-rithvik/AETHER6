"""Run-level metrics, accumulated from every tick after the warm-up period."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Any

import numpy as np

from .config import SimulationConfig
from .energy import energy_efficiency_bit_per_joule
from .user_equipment import Devices

if TYPE_CHECKING:
    from .engine import TickResult

# Log-spaced latency bins keep memory constant; percentiles are exact to about 3 %.
LATENCY_EDGES_S = np.logspace(-4, 2, 481)


class MetricsAccumulator:
    def __init__(self, config: SimulationConfig, bs_ids: list[str]) -> None:
        self.warmup_s = config.warmup_s
        self.max_latency_ms = config.scheduler.max_latency_ms
        self.bs_ids = bs_ids
        self.observed_s = 0.0
        self.arrived = self.served = self.lost = 0.0
        self.device_ticks = self.service_ticks = self.qos_ticks = 0
        self.critical_ticks = self.critical_service_ticks = 0
        self.handovers = self.drops = 0
        self.overload_trips = 0
        self.latency_sum = 0.0
        self.latency_histogram = np.zeros(len(LATENCY_EDGES_S) - 1, dtype=np.int64)
        self.energy_j = np.zeros(len(bs_ids))
        self.utilisation = np.zeros(len(bs_ids))
        self._digest = hashlib.sha256()

    def add(self, tick: TickResult, devices: Devices) -> None:
        for array in (devices.position, tick.sinr, tick.served_bits, devices.queue_bits):
            self._digest.update(np.ascontiguousarray(array).tobytes())
        if tick.time_s <= self.warmup_s + 1e-9:
            return
        self.observed_s += tick.dt
        self.arrived += float(tick.arrived_bits.sum())
        self.served += float(tick.served_bits.sum())
        self.lost += float(tick.lost_bits.sum())
        self.device_ticks += len(tick.service_ok)
        self.service_ticks += int(tick.service_ok.sum())
        self.qos_ticks += int(tick.qos_ok.sum())
        critical = devices.priority == 0
        self.critical_ticks += int(critical.sum())
        self.critical_service_ticks += int(tick.service_ok[critical].sum())
        self.handovers += int(tick.handover.sum())
        self.drops += int(tick.dropped.sum())
        latency = tick.latency_s[np.isfinite(tick.latency_s)]
        self.latency_sum += float(latency.sum())
        clipped = np.clip(latency, LATENCY_EDGES_S[0], LATENCY_EDGES_S[-1])
        self.latency_histogram += np.histogram(clipped, LATENCY_EDGES_S)[0]
        self.energy_j += tick.power_w * tick.dt
        self.utilisation += tick.prb_utilisation * tick.dt

    def trajectory_sha256(self) -> str:
        """Fingerprint of the run; equal for equal config, seed, platform and library versions."""
        return self._digest.hexdigest()

    def _latency_percentile_ms(self, q: float) -> float | None:
        total = self.latency_histogram.sum()
        if total == 0:
            return None
        index = int(np.searchsorted(np.cumsum(self.latency_histogram), q / 100 * total))
        centre = float(np.sqrt(LATENCY_EDGES_S[index] * LATENCY_EDGES_S[index + 1]) * 1e3)
        return min(centre, self.max_latency_ms)

    def summary(self) -> dict[str, Any]:
        samples = int(self.latency_histogram.sum())
        energy = float(self.energy_j.sum())
        seconds = max(self.observed_s, 1e-12)

        def ratio(part: float, whole: float) -> float | None:
            return part / whole if whole else None

        return {
            "observed_s": self.observed_s,
            "availability": ratio(self.service_ticks, self.device_ticks),
            "critical_availability": ratio(self.critical_service_ticks, self.critical_ticks),
            "qos_satisfied_ratio": ratio(self.qos_ticks, self.device_ticks),
            "offered_traffic_mbps": self.arrived / seconds / 1e6,
            "throughput_mbps": self.served / seconds / 1e6,
            "packet_loss_ratio": ratio(self.lost, self.lost + self.served),
            "latency_mean_ms": ratio(self.latency_sum * 1e3, samples),
            "latency_p50_ms": self._latency_percentile_ms(50),
            "latency_p95_ms": self._latency_percentile_ms(95),
            "latency_p99_ms": self._latency_percentile_ms(99),
            "energy_kj": energy / 1e3,
            "mean_power_w": energy / seconds,
            "energy_efficiency_kbit_per_j": energy_efficiency_bit_per_joule(self.served, energy)
            / 1e3,
            "handovers": self.handovers,
            "dropped_connections": self.drops,
            "overload_trips": self.overload_trips,
            "energy_kj_per_base_station": dict(
                zip(self.bs_ids, (self.energy_j / 1e3).tolist(), strict=True)
            ),
            "utilisation_per_base_station": dict(
                zip(self.bs_ids, (self.utilisation / seconds).tolist(), strict=True)
            ),
        }
