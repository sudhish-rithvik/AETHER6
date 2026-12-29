"""Features from station telemetry. The same code serves training and live prediction.

Every feature at time t uses samples up to t only. Station names, positions, the time and the run
are not features, so that a model cannot memorise them. The available bandwidth is left out too: in
this simulator it follows the true health without any noise, which no real counter would.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from backend.simulation.telemetry import Table
from backend.simulation.units import FloatArray

WINDOW = 60  # samples needed before the first prediction

# Channel -> value that stands for "nothing to measure" (sensor silent, or no devices)
CHANNELS = {
    "health_reading": 1.0,
    "temperature_c": 45.0,
    "resource_utilisation": 0.0,
    "offered_traffic_mbps": 0.0,
    "throughput_mbps": 0.0,
    "queue_mbit": 0.0,
    "packet_loss_ratio": 0.0,
    "latency_ms": 0.0,
    "sinr_p50_db": 15.0,
    "sinr_p10_db": 10.0,
    "connected_devices": 0.0,
    "backhaul_utilisation": 0.0,
    "backhaul_capacity_mbps": 0.0,
    "handovers_in": 0.0,
    "handovers_out": 0.0,
}
NEIGHBOUR_CHANNELS = ("resource_utilisation", "offered_traffic_mbps", "connected_devices")
NEIGHBOURS = 3
STATISTICS = ("now", "mean10", "mean60", "slope10", "slope30", "std30")

FEATURES = [f"{c}.{s}" for c in CHANNELS for s in STATISTICS] + [
    f"neighbour_{c}.{s}" for c in NEIGHBOUR_CHANNELS for s in ("now", "mean10", "slope30")
]


def channel_array(tables: Sequence[Table]) -> FloatArray:
    """Station tables of consecutive samples -> (time, station, channel), gaps filled."""
    names = list(CHANNELS)
    data = np.stack(
        [np.stack([np.asarray(t[c], dtype=float) for c in names], axis=-1) for t in tables]
    )
    return fill(data)


def fill(data: FloatArray) -> FloatArray:
    return np.where(np.isfinite(data), data, np.array(list(CHANNELS.values())))


def neighbour_index(position: FloatArray) -> np.ndarray:
    """The nearest stations of each station, (station, NEIGHBOURS or fewer)."""
    gap = np.hypot(*(position[:, None] - position[None]).transpose(2, 0, 1))
    np.fill_diagonal(gap, np.inf)
    return np.argsort(gap, axis=1, kind="stable")[:, : min(NEIGHBOURS, len(position) - 1)]


def build_features(data: FloatArray, neighbours: np.ndarray) -> FloatArray:
    """(time, station, channel) -> (time - WINDOW + 1, station, feature)."""
    steps, stations, _ = data.shape
    if steps < WINDOW:
        raise ValueError(f"at least {WINDOW} samples are needed, got {steps}")
    names = list(CHANNELS)
    now = data[WINDOW - 1 :]
    own = {
        "now": now,
        "mean10": _mean(data, 10),
        "mean60": _mean(data, 60),
        "slope10": _slope(data, 10),
        "slope30": _slope(data, 30),
        "std30": _std(data, 30),
    }
    parts = [own[s][:, :, k] for k in range(len(names)) for s in STATISTICS]
    for channel in NEIGHBOUR_CHANNELS:
        k = names.index(channel)
        for s in ("now", "mean10", "slope30"):
            values = own[s][:, :, k]
            if neighbours.shape[1] == 0:
                parts.append(np.zeros((len(values), stations)))
            else:
                parts.append(values[:, neighbours].mean(axis=2))
    return np.stack(parts, axis=-1)


def _windows(data: FloatArray, length: int) -> FloatArray:
    """Trailing windows that end at each time from WINDOW - 1 on; the window is the last axis."""
    view = np.lib.stride_tricks.sliding_window_view(data, length, axis=0)
    return view[WINDOW - length :]


def _mean(data: FloatArray, length: int) -> FloatArray:
    return np.asarray(_windows(data, length).mean(axis=-1))


def _std(data: FloatArray, length: int) -> FloatArray:
    return np.asarray(_windows(data, length).std(axis=-1))


def _slope(data: FloatArray, length: int) -> FloatArray:
    """Least-squares slope per sample."""
    x = np.arange(length) - (length - 1) / 2
    return np.asarray(_windows(data, length) @ (x / (x @ x)))
