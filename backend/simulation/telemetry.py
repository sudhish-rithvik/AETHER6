"""Collects what a monitoring system could observe, plus separate ground truth for labelling."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from .base_station import BaseStations, BSMode
from .config import SimulationConfig
from .units import FloatArray, linear_to_db
from .user_equipment import Devices

if TYPE_CHECKING:
    from .engine import TickResult

Table = dict[str, Any]  # column name -> array or list, all of equal length


@dataclass(frozen=True)
class TelemetrySample:
    """One collection interval. Rates and ratios are averaged over it; states are its last tick.

    `ground_truth` holds simulator internals used to label datasets. It is kept apart so that it
    cannot leak into model features by accident.
    """

    time_s: float
    network: Table
    base_stations: Table
    devices: Table
    ground_truth: Table


class TelemetryCollector:
    def __init__(self, config: SimulationConfig) -> None:
        self.config = config
        self.ticks_per_sample = round(config.telemetry.interval_s / config.time_step_s)
        size = max(int(config.telemetry.history_window_s / config.telemetry.interval_s), 1)
        self.history: deque[TelemetrySample] = deque(maxlen=size)
        self._ticks: list[TickResult] = []

    def add(
        self, tick: TickResult, bs: BaseStations, ue: Devices, rng: np.random.Generator
    ) -> TelemetrySample | None:
        self._ticks.append(tick)
        if len(self._ticks) < self.ticks_per_sample:
            return None
        sample = self._summarise(self._ticks, bs, ue, rng)
        self._ticks = []
        self.history.append(sample)
        return sample

    def _summarise(
        self, ticks: list[TickResult], bs: BaseStations, ue: Devices, rng: np.random.Generator
    ) -> TelemetrySample:
        last = ticks[-1]
        span = sum(t.dt for t in ticks)
        n_bs, n_ue = len(bs), len(ue)

        def per_site(name: str) -> FloatArray:
            """Sum a per-device quantity over the devices each station served, tick by tick."""
            total = np.zeros(n_bs)
            for t in ticks:
                on = t.serving >= 0
                total += np.bincount(t.serving[on], getattr(t, name)[on], minlength=n_bs)
            return total

        def mean(name: str) -> FloatArray:
            return np.asarray(np.mean([getattr(t, name) for t in ticks], axis=0))

        arrived = np.sum([t.arrived_bits for t in ticks], axis=0)
        served = np.sum([t.served_bits for t in ticks], axis=0)
        lost = np.sum([t.lost_bits for t in ticks], axis=0)
        latency = _nanmean(np.stack([t.latency_s for t in ticks]))
        power = mean("power_w")
        on = last.serving >= 0
        sinr_db = np.where(on, linear_to_db(last.sinr), np.nan)
        site_latency = np.full(n_bs, np.nan)
        site_sinr = np.full((3, n_bs), np.nan)
        for site in range(n_bs):
            members = last.serving == site
            if members.any():
                site_sinr[:, site] = np.percentile(sinr_db[members], [10, 50, 90])
                values = latency[members]
                if np.isfinite(values).any():
                    site_latency[site] = np.nanmean(values)
        moved = np.zeros(n_bs)
        left = np.zeros(n_bs)
        drops = np.zeros(n_bs)
        for t in ticks:
            handed = t.handover
            moved += np.bincount(t.serving[handed], minlength=n_bs)
            left += np.bincount(t.previous_serving[handed], minlength=n_bs)
            drops += np.bincount(t.previous_serving[t.dropped], minlength=n_bs)
        site_served, site_lost = per_site("served_bits"), per_site("lost_bits")

        # Sensors: noisy, and silent once the station has failed
        health_cfg = self.config.health
        noise = rng.normal(size=(2, n_bs))
        up = bs.mode != BSMode.FAILED
        health = np.clip(bs.sensed_health + health_cfg.health_sensor_noise * noise[0], 0, 1)
        temperature = (
            health_cfg.base_temperature_c
            + health_cfg.load_temperature_c * last.prb_utilisation
            + health_cfg.fault_temperature_c * (1 - bs.sensed_health)
            + health_cfg.temperature_noise_c * noise[1]
        )
        prb_mhz = self.config.radio.prb_bandwidth_khz / 1e3
        stamp = last.time_s

        base_stations: Table = {
            "timestamp_s": np.full(n_bs, stamp),
            "base_station_id": bs.ids,
            "cell_type": ["small" if s else "macro" for s in bs.is_small],
            "x_m": bs.position[:, 0].copy(),
            "y_m": bs.position[:, 1].copy(),
            "state": [BSMode(m).name.lower() for m in bs.mode],
            "tx_power_dbm": bs.tx_power_dbm.copy(),
            "cell_offset_db": bs.cell_offset_db.copy(),
            "connected_devices": np.bincount(last.serving[on], minlength=n_bs),
            "resource_utilisation": mean("prb_utilisation"),
            "available_bandwidth_mhz": last.available_prb * prb_mhz,
            "offered_traffic_mbps": per_site("arrived_bits") / span / 1e6,
            "throughput_mbps": site_served / span / 1e6,
            "queue_mbit": np.bincount(last.serving[on], ue.queue_bits[on], minlength=n_bs) / 1e6,
            "packet_loss_ratio": _ratio(site_lost, site_lost + site_served),
            "latency_ms": site_latency * 1e3,
            "sinr_p10_db": site_sinr[0],
            "sinr_p50_db": site_sinr[1],
            "sinr_p90_db": site_sinr[2],
            "power_w": power,
            "energy_j": power * span,
            "backhaul_capacity_mbps": bs.own_backhaul_bps() / 1e6,
            "backhaul_relay": [bs.ids[v] if v >= 0 else "" for v in bs.relay_via],
            "backhaul_utilisation": mean("backhaul_utilisation"),
            "handovers_in": moved.astype(np.int64),
            "handovers_out": left.astype(np.int64),
            "dropped_connections": drops.astype(np.int64),
            "health_reading": np.where(up, health, np.nan),
            "temperature_c": np.where(up, temperature, np.nan),
        }
        devices: Table = {
            "timestamp_s": np.full(n_ue, stamp),
            "device_id": ue.ids,
            "device_type": [ue.class_names[i] for i in ue.class_index],
            "priority": ue.priority.copy(),
            "x_m": ue.position[:, 0].copy(),
            "y_m": ue.position[:, 1].copy(),
            "speed_mps": np.hypot(*ue.velocity.T),
            "base_station_id": [bs.ids[s] if s >= 0 else "" for s in last.serving],
            "connected": on,
            "service_available": last.service_ok,
            "rsrp_dbm": last.rsrp_dbm,
            "sinr_db": sinr_db,
            "offered_traffic_mbps": arrived / span / 1e6,
            "throughput_mbps": served / span / 1e6,
            "queue_mbit": ue.queue_bits / 1e6,
            "latency_ms": latency * 1e3,
            "packet_loss_ratio": _ratio(lost, lost + served),
        }
        network = network_table(ticks, bs, ue)
        ground_truth: Table = {
            "timestamp_s": np.full(n_bs, stamp),
            "base_station_id": bs.ids,
            "true_health": bs.health.copy(),
            "failed": bs.mode == BSMode.FAILED,
            "backhaul_capacity_factor": bs.backhaul_factor.copy(),
        }
        return TelemetrySample(stamp, network, base_stations, devices, ground_truth)


def network_table(ticks: list[TickResult], bs: BaseStations, ue: Devices) -> Table:
    """Network-wide figures of one collection interval."""

    def mean(name: str) -> FloatArray:
        return np.asarray(np.mean([getattr(t, name) for t in ticks], axis=0))

    last, span = ticks[-1], sum(t.dt for t in ticks)
    arrived = np.sum([t.arrived_bits for t in ticks], axis=0)
    served = np.sum([t.served_bits for t in ticks], axis=0)
    lost = np.sum([t.lost_bits for t in ticks], axis=0)
    latency = _nanmean(np.stack([t.latency_s for t in ticks]))
    on = last.serving >= 0
    power = mean("power_w")
    stamp = last.time_s
    finite = latency[np.isfinite(latency)]
    critical = ue.priority == 0
    ok = mean("service_ok")
    return {
        "timestamp_s": [stamp],
        "active_base_stations": [int((bs.mode == BSMode.ACTIVE).sum())],
        "sleeping_base_stations": [int((bs.mode == BSMode.SLEEPING).sum())],
        "failed_base_stations": [int((bs.mode == BSMode.FAILED).sum())],
        "connected_devices": [int(on.sum())],
        "availability": [float(ok.mean())],
        "critical_availability": [float(ok[critical].mean()) if critical.any() else np.nan],
        "qos_satisfied_ratio": [float(mean("qos_ok").mean())],
        "offered_traffic_mbps": [float(arrived.sum() / span / 1e6)],
        "throughput_mbps": [float(served.sum() / span / 1e6)],
        "packet_loss_ratio": [float(_ratio(lost.sum(), lost.sum() + served.sum()))],
        "latency_mean_ms": [float(finite.mean() * 1e3) if len(finite) else np.nan],
        "latency_p95_ms": [float(np.percentile(finite, 95) * 1e3) if len(finite) else np.nan],
        "power_w": [float(power.sum())],
        "energy_efficiency_kbit_per_j": [float(served.sum() / (power.sum() * span) / 1e3)],
        "handovers": [int(sum(t.handover.sum() for t in ticks))],
        "dropped_connections": [int(sum(t.dropped.sum() for t in ticks))],
    }


def _ratio(part: Any, whole: Any) -> FloatArray:
    part, whole = np.asarray(part, dtype=float), np.asarray(whole, dtype=float)
    return np.divide(part, whole, out=np.zeros_like(part), where=whole > 0)


def _nanmean(values: FloatArray) -> FloatArray:
    finite = np.isfinite(values)
    count = finite.sum(axis=0)
    total = np.where(finite, values, 0.0).sum(axis=0)
    return np.divide(total, count, out=np.full(values.shape[1], np.nan), where=count > 0)
