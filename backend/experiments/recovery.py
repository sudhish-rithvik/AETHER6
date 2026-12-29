"""How fast a disruption was noticed and how fast service came back.

This is evaluation code: unlike a controller, it knows when each fault really started.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from backend.controllers.base import Incident
from backend.simulation.failure_injection import LogEntry

REFERENCE_S = 30.0  # service quality before the fault is averaged over this time
TOLERANCE = 0.02  # allowed gap to that reference, in share of devices
HOLD_S = 10.0  # quality must stay within the tolerance this long to count as recovered
DISRUPTIONS = {"bs_failed", "backhaul_degradation", "traffic_scale", "interference"}


@dataclass(frozen=True)
class Recovery:
    kind: str
    target: str
    start_s: float
    end_s: float  # repair, or the end of the run
    detection_s: float | None  # None: no incident was raised for this station in time
    recovery_s: float | None  # 0: never left the tolerance; None: only the repair helped, if at all
    lost_quality_s: float  # integral of the gap to the reference, in s of a full outage


def analyse(
    time_s: Sequence[float],
    quality: Sequence[float],
    log: Sequence[LogEntry],
    incidents: Sequence[Incident],
) -> list[Recovery]:
    t, q = np.asarray(time_s), np.asarray(quality)
    interval = float(t[1] - t[0]) if len(t) > 1 else 1.0
    results = []
    for number, entry in enumerate(log):
        kind = entry.type if entry.type == "bs_failed" else entry.detail
        if kind not in DISRUPTIONS or entry.type not in ("event_started", "bs_failed"):
            continue
        end = _end(log[number + 1 :], entry, float(t[-1]))
        before = q[(t > entry.time_s - REFERENCE_S) & (t <= entry.time_s)]
        if not len(before):
            continue
        reference = float(before.mean())
        during = (t > entry.time_s) & (t <= end)
        times, gap = t[during], reference - q[during]
        results.append(
            Recovery(
                kind,
                entry.target,
                entry.time_s,
                end,
                _detection(incidents, entry, end),
                _recovery(times - entry.time_s, gap <= TOLERANCE, interval),
                float(np.maximum(gap, 0).sum() * interval),
            )
        )
    return results


def _end(later: Sequence[LogEntry], start: LogEntry, last: float) -> float:
    for entry in later:
        if entry.target != start.target:
            continue
        repaired = start.type == "bs_failed" and entry.type == "bs_restored"
        ended = entry.type == "event_ended" and entry.detail == start.detail
        if repaired or (start.type == "event_started" and ended):
            return entry.time_s
    return last


def _detection(incidents: Sequence[Incident], start: LogEntry, end: float) -> float | None:
    found = [
        i.opened_s - start.time_s
        for i in incidents
        if start.target and i.station == start.target and start.time_s <= i.opened_s <= end
    ]
    return min(found, default=None)


def _recovery(elapsed: np.ndarray, fine: np.ndarray, interval: float) -> float | None:
    """Start of the first period of HOLD_S within the tolerance, after the first dip."""
    if fine.all():
        return 0.0
    needed = max(round(HOLD_S / interval), 1)
    streak = 0
    for index in range(int(np.argmin(fine)), len(fine)):
        streak = streak + 1 if fine[index] else 0
        if streak == needed:
            return float(elapsed[index - needed + 1] - interval)
    return None
