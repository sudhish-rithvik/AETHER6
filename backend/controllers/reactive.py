"""Reactive self-healing: fixed thresholds and fixed responses, no prediction.

This is baseline B of the research plan. It is meant to be a fair opponent for the later
controllers, so its responses are the ones an operator would reasonably configure.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from backend.simulation.config import SimulationConfig

from .base import Action, Incident, Observation
from .incidents import IncidentDetector, Thresholds

DRAIN_DB = -24.0  # the 3GPP limit; devices right next to the station may still stay


@dataclass(frozen=True)
class ReactiveSettings:
    thresholds: Thresholds = field(default_factory=Thresholds)
    compensating_neighbours: int = 3
    # Extra power also means extra interference, so it is used only if devices stay without a
    # cell after an outage, not after every outage
    boost_unserved_share: float = 0.01
    boost_confirm: int = 5
    relief_step_db: float = 2.0
    max_relief_db: float = 4.0  # more than this moved devices to clearly worse links
    relief_interval_s: float = 5.0
    release_interval_s: float = 30.0
    spare_load: float = 0.7  # a neighbour above this load cannot take over devices


class ReactiveController:
    """Derives the desired setting of every station from the open incidents, and issues commands
    only where that differs from what it asked for last. Closing an incident therefore undoes its
    actions, and settings chosen by hand are left alone unless an incident concerns them.
    """

    name: str = "reactive"

    def __init__(self, config: SimulationConfig, settings: ReactiveSettings | None = None) -> None:
        topo = config.topology
        self.settings = settings or ReactiveSettings()
        self.ids = config.base_station_ids
        classes = [topo.macro] * topo.num_macro + [topo.small] * topo.num_small
        self.nominal_power = [c.tx_power_dbm for c in classes]
        self.max_power = [c.max_tx_power_dbm for c in classes]
        self.can_relay = [c.relay_capacity_mbps > 0 for c in classes]
        self.detector = IncidentDetector(
            self.ids, [c.backhaul_capacity_mbps for c in classes], self.settings.thresholds
        )
        n = len(self.ids)
        self.power = list(self.nominal_power)
        self.offset = [0.0] * n
        self.relay: list[int | None] = [None] * n
        self.boosted: set[int] = set()  # outages that left a coverage hole
        self.unserved_streak = 0
        self.relief = [0.0] * n
        self.relief_changed = [-np.inf] * n

    @property
    def incidents(self) -> list[Incident]:
        return self.detector.incidents

    def decide(self, observation: Observation) -> list[Action]:
        now, table = observation.time_s, observation.base_stations
        self.detector.update(now, table)
        state = np.array(table["state"])
        load = table["resource_utilisation"]
        position = np.column_stack([table["x_m"], table["y_m"]])
        gap = np.hypot(*(position[:, None] - position[None]).transpose(2, 0, 1))
        near = [[j for j in np.argsort(gap[i]) if j != i] for i in range(len(self.ids))]
        find = self.detector.find
        count = self.settings.compensating_neighbours

        unserved = 1 - float(np.mean(observation.devices["connected"]))
        hole = unserved > self.settings.boost_unserved_share
        self.unserved_streak = self.unserved_streak + 1 if hole else 0

        actions: list[Action] = []
        power = list(self.nominal_power)
        power_cause: dict[int, Incident] = {}
        offset = [0.0] * len(self.ids)
        offset_cause: dict[int, tuple[Incident | None, str]] = {}
        relay: list[int | None] = [None] * len(self.ids)

        for i, station in enumerate(self.ids):
            outage = find("outage", station)
            if outage and self.unserved_streak >= self.settings.boost_confirm:
                self.boosted.add(outage.id)
            if outage and outage.id in self.boosted:
                for j in [j for j in near[i] if state[j] == "active"][:count]:
                    power[j] = self.max_power[j]
                    power_cause[j] = outage
            jam = find("congestion", station)
            if outage or jam:
                wake = self._wake_nearest(near[i], state, outage or jam)
                if all(a.station != w.station for a in actions for w in wake):
                    actions += wake

            worn, cut = find("equipment_fault", station), find("backhaul_fault", station)
            self._update_relief(i, now, jam, near[i], state, load)
            if cut and self.can_relay[i]:
                relay[i] = self._relay_for(i, near[i], state)
            if worn:
                offset[i] = DRAIN_DB
                offset_cause[i] = (worn, "move devices away before the equipment fails")
            elif cut and relay[i] is None:
                offset[i] = DRAIN_DB
                offset_cause[i] = (cut, "no relay available: move devices to other cells")
            elif self.relief[i] > 0:
                offset[i] = -self.relief[i]
                offset_cause[i] = (jam, "shift edge devices to less loaded neighbours")

        for i, station in enumerate(self.ids):
            if power[i] != self.power[i]:
                p = power_cause.get(i)
                why = f"cover the area of {p.station}" if p else "outage over: back to nominal"
                actions.append(Action("set_tx_power", station, power[i], why, p.id if p else None))
            if relay[i] != self.relay[i]:
                via = relay[i]
                cause = find("backhaul_fault", station)
                why = "backhaul repaired" if cause is None else "carry traffic over a neighbour"
                target = None if via is None else self.ids[via]
                number = cause.id if cause else None
                actions.append(Action("relay_backhaul", station, target, why, number))
            if offset[i] != self.offset[i]:
                incident, why = offset_cause.get(i, (None, "incident over: undo the bias"))
                number = incident.id if incident else None
                actions.append(Action("set_cell_offset", station, offset[i], why, number))
        self.power, self.offset, self.relay = power, offset, relay
        return actions

    def _wake_nearest(
        self, near: list[int], state: np.ndarray, incident: Incident | None
    ) -> list[Action]:
        """Wake the closest sleeping neighbour, one at a time."""
        assert incident is not None
        close = near[: 2 * self.settings.compensating_neighbours]
        if any(state[j] == "waking" for j in close):
            return []
        for j in close:
            if state[j] == "sleeping":
                why = f"add capacity near {incident.station}"
                return [Action("wake", self.ids[j], None, why, incident.id)]
        return []

    def _relay_for(self, i: int, near: list[int], state: np.ndarray) -> int | None:
        def fits(j: int) -> bool:
            return bool(state[j] == "active") and not self.detector.find(
                "backhaul_fault", self.ids[j]
            )

        current = self.relay[i]
        if current is not None and fits(current):
            return current
        return next((j for j in near[: self.settings.compensating_neighbours] if fits(j)), None)

    def _update_relief(
        self,
        i: int,
        now: float,
        jam: Incident | None,
        near: list[int],
        state: np.ndarray,
        load: np.ndarray,
    ) -> None:
        s = self.settings
        waited = now - self.relief_changed[i]
        spare = any(state[j] == "active" and load[j] < s.spare_load for j in near[:6])
        if jam and spare and waited >= s.relief_interval_s and self.relief[i] < s.max_relief_db:
            self.relief[i] += s.relief_step_db
            self.relief_changed[i] = now
        elif not jam and self.relief[i] > 0 and waited >= s.release_interval_s:
            self.relief[i] -= s.relief_step_db
            self.relief_changed[i] = now
