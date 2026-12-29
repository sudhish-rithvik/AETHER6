"""Device state and cell association (attachment, handover, loss of service)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import AssociationConfig, DevicesConfig
from .units import BoolArray, FloatArray, IntArray


@dataclass
class Devices:
    ids: list[str]
    class_names: list[str]
    class_index: IntArray
    position: FloatArray
    velocity: FloatArray
    waypoint: FloatArray
    speed: FloatArray
    pause_s: FloatArray
    traffic_on: BoolArray
    queue_bits: FloatArray
    serving: IntArray  # base station index, or -1
    candidate: IntArray  # handover target being timed, or -1
    candidate_s: FloatArray
    reattach_s: FloatArray  # time left before a dropped device may attach again
    # Static per-device parameters, expanded from the device class
    priority: IntArray
    on_rate_bps: FloatArray
    mean_on_s: FloatArray
    mean_off_s: FloatArray
    packet_bits: FloatArray
    buffer_bits: FloatArray
    min_throughput_bps: FloatArray
    max_latency_s: FloatArray

    @classmethod
    def create(cls, config: DevicesConfig, position: FloatArray) -> Devices:
        names = list(config.classes)
        counts = [config.classes[k].count for k in names]
        index = np.repeat(np.arange(len(names)), counts)
        n = len(index)

        def values(name: str) -> FloatArray:
            per_class = np.array(
                [getattr(config.classes[k], name) for k in names], dtype=np.float64
            )
            return per_class[index]

        return cls(
            ids=[f"UE-{i + 1:04d}" for i in range(n)],
            class_names=names,
            class_index=index,
            position=position,
            velocity=np.zeros((n, 2)),
            waypoint=position.copy(),
            speed=np.zeros(n),
            pause_s=np.zeros(n),
            traffic_on=np.zeros(n, dtype=bool),
            queue_bits=np.zeros(n),
            serving=np.full(n, -1, dtype=np.int64),
            candidate=np.full(n, -1, dtype=np.int64),
            candidate_s=np.zeros(n),
            reattach_s=np.zeros(n),
            priority=values("priority").astype(np.int64),
            on_rate_bps=values("on_rate_mbps") * 1e6,
            mean_on_s=values("mean_on_s"),
            mean_off_s=values("mean_off_s"),
            packet_bits=values("packet_size_bytes") * 8,
            buffer_bits=values("buffer_mbit") * 1e6,
            min_throughput_bps=values("min_throughput_mbps") * 1e6,
            max_latency_s=values("max_latency_ms") / 1e3,
        )

    def __len__(self) -> int:
        return len(self.ids)


@dataclass(frozen=True)
class AssociationResult:
    handover: BoolArray  # changed cell without losing service
    dropped: BoolArray  # lost its cell this tick
    previous: IntArray


def update_association(
    devices: Devices,
    rsrp_dbm: FloatArray,
    usable: BoolArray,
    graceful: BoolArray,
    cell_offset_db: FloatArray,
    config: AssociationConfig,
    dt: float,
) -> AssociationResult:
    """Strongest-cell attachment, with an A3-style handover rule (hysteresis + time to trigger).

    A device whose cell disappears abruptly loses service for `reattach_delay_s` and then looks
    for a new cell by itself: this is ordinary terminal behaviour, not network self-healing.
    Cells flagged `graceful` (put to sleep on purpose) hand their devices over first.
    """
    previous = devices.serving.copy()
    rows = np.arange(len(devices))
    measured = np.where(usable[None, :], rsrp_dbm, -np.inf)
    reachable = measured >= config.min_rsrp_dbm
    biased = np.where(reachable, measured + cell_offset_db[None, :], -np.inf)
    best = biased.argmax(axis=1)
    covered = reachable.any(axis=1)

    attached = devices.serving >= 0
    index = np.maximum(devices.serving, 0)
    lost = attached & ~reachable[rows, index]
    moved_off = lost & graceful[index] & covered
    dropped = lost & ~moved_off
    devices.serving[moved_off] = best[moved_off]
    devices.serving[dropped] = -1

    # Unattached devices wait out the search time, then take the best reachable cell
    devices.reattach_s[~attached] = np.maximum(devices.reattach_s[~attached] - dt, 0.0)
    devices.reattach_s[dropped] = config.reattach_delay_s
    joining = ~attached & covered & (devices.reattach_s <= 1e-9)
    devices.serving[joining] = best[joining]

    # Regular handover: a neighbour must stay better than the serving cell for long enough
    stable = attached & ~lost
    better = np.zeros(len(devices), dtype=bool)
    gain = biased[rows[stable], best[stable]] - biased[rows[stable], index[stable]]
    better[stable] = gain > config.handover_hysteresis_db
    same = better & (devices.candidate == best)
    devices.candidate_s = np.where(same, devices.candidate_s + dt, 0.0)
    devices.candidate = np.where(better, best, -1)
    trigger = better & (devices.candidate_s >= config.time_to_trigger_s - 1e-9)
    devices.serving[trigger] = best[trigger]
    devices.candidate[trigger] = -1
    devices.candidate_s[trigger] = 0.0
    return AssociationResult(trigger | moved_off, dropped, previous)
