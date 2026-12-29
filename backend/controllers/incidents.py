"""Threshold-based incident detection on telemetry."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from backend.simulation.telemetry import Table
from backend.simulation.units import BoolArray

from .base import Incident


@dataclass(frozen=True)
class Thresholds:
    """An incident opens after its condition held for `confirm` samples in a row, and closes after
    the (stricter) all-clear condition held for `clear` samples in a row."""

    outage_confirm: int = 2  # silence for 2 s: one lost report is not an outage
    outage_clear: int = 2
    backhaul_open: float = 0.2  # share of the nominal link capacity
    backhaul_close: float = 0.8
    backhaul_confirm: int = 2
    backhaul_clear: int = 5
    health_open: float = 0.4
    health_close: float = 0.8
    health_confirm: int = 5  # the health sensor is noisy
    health_clear: int = 5
    load_open: float = 0.9
    load_close: float = 0.6
    load_confirm: int = 5
    load_clear: int = 15


class IncidentDetector:
    def __init__(self, ids: list[str], nominal_backhaul_mbps: list[float], t: Thresholds) -> None:
        self.ids, self.t = ids, t
        self.nominal_backhaul = np.array(nominal_backhaul_mbps)
        self.incidents: list[Incident] = []
        self.active: dict[tuple[str, str], Incident] = {}
        self._streak: dict[tuple[str, str], int] = {}

    def update(self, time_s: float, table: Table) -> None:
        t = self.t
        state = np.array(table["state"])
        failed, up = state == "failed", state == "active"
        capacity = table["backhaul_capacity_mbps"] / self.nominal_backhaul
        health = table["health_reading"]
        load = table["resource_utilisation"]
        # Comparisons with a silent sensor (NaN) are false, so they neither open nor close anything
        self._rule(
            "outage", time_s, failed, ~failed, t.outage_confirm, t.outage_clear,
            lambda i: "no reports from the station",
        )  # fmt: skip
        self._rule(
            "backhaul_fault", time_s, ~failed & (capacity <= t.backhaul_open),
            capacity >= t.backhaul_close, t.backhaul_confirm, t.backhaul_clear,
            lambda i: f"link capacity at {capacity[i]:.0%} of nominal",
        )  # fmt: skip
        self._rule(
            "equipment_fault", time_s, health <= t.health_open, failed | (health >= t.health_close),
            t.health_confirm, t.health_clear, lambda i: f"health sensor at {health[i]:.0%}",
        )  # fmt: skip
        self._rule(
            "congestion", time_s, up & (load >= t.load_open), ~up | (load <= t.load_close),
            t.load_confirm, t.load_clear, lambda i: f"radio load at {load[i]:.0%}",
        )  # fmt: skip

    def _rule(
        self,
        kind: str,
        time_s: float,
        bad: BoolArray,
        good: BoolArray,
        confirm: int,
        clear: int,
        evidence: object,
    ) -> None:
        assert callable(evidence)
        for i, station in enumerate(self.ids):
            key = (kind, station)
            incident = self.active.get(key)
            holds = bool(good[i] if incident else bad[i])
            self._streak[key] = self._streak.get(key, 0) + 1 if holds else 0
            if self._streak[key] < (clear if incident else confirm):
                continue
            self._streak[key] = 0
            if incident:
                incident.closed_s = time_s
                del self.active[key]
            else:
                new = Incident(len(self.incidents) + 1, kind, station, time_s, evidence(i))
                self.incidents.append(new)
                self.active[key] = new

    def find(self, kind: str, station: str) -> Incident | None:
        return self.active.get((kind, station))
