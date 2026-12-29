"""Applies scheduled and manually injected events to the network."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .base_station import BaseStations, BSMode
from .config import (
    AnyEvent,
    BackhaulEvent,
    DegradationEvent,
    FailureEvent,
    InterferenceEvent,
    SleepEvent,
    TrafficEvent,
)
from .units import FloatArray

EPS = 1e-9


@dataclass
class LogEntry:
    time_s: float
    type: str
    target: str = ""
    detail: str = ""


@dataclass
class _Tracked:
    event: AnyEvent
    started: bool = False
    held_health: float | None = None  # set when a clone must not know how a fault evolves


@dataclass
class FailureInjector:
    """Holds pending and active events; finished events are discarded.

    Overlapping events combine: backhaul and traffic factors multiply, the worst health wins,
    and a station stays failed until every fault that brought it down has been repaired.
    """

    ids: list[str]
    tracked: list[_Tracked] = field(default_factory=list)

    def add(self, event: AnyEvent) -> None:
        target = getattr(event, "target", None)
        if target is not None and target not in self.ids:
            raise ValueError(f"unknown base station {target!r}")
        self.tracked.append(_Tracked(event))

    def step(self, time_s: float, stations: BaseStations) -> list[LogEntry]:
        log: list[LogEntry] = []
        keep: list[_Tracked] = []
        for item in self.tracked:
            event = item.event
            target = getattr(event, "target", "")
            if not item.started and event.time_s <= time_s + EPS:
                item.started = True
                log.append(LogEntry(time_s, "event_started", target, event.type))
                if isinstance(event, SleepEvent):
                    index = self.ids.index(target)
                    if stations.mode[index] == BSMode.ACTIVE:
                        stations.mode[index] = BSMode.SLEEPING
                        log.append(LogEntry(time_s, "bs_sleeping", target))
            if (
                item.started
                and event.duration_s is not None
                and time_s + EPS >= event.time_s + event.duration_s
            ):
                log.append(LogEntry(time_s, "event_ended", target, event.type))
                if isinstance(event, SleepEvent):
                    log += begin_wake(stations, self.ids.index(target), time_s)
                continue
            keep.append(item)
        self.tracked = keep
        log += self._apply(time_s, stations)
        return log

    def _apply(self, time_s: float, stations: BaseStations) -> list[LogEntry]:
        log: list[LogEntry] = []
        stations.health[:] = 1.0
        stations.sensed_health[:] = 1.0
        stations.backhaul_factor[:] = 1.0
        down: dict[int, str] = {}
        for item in self.tracked:
            event = item.event
            if not item.started:
                continue
            if isinstance(event, FailureEvent):
                down[self.ids.index(event.target)] = event.type
            elif isinstance(event, DegradationEvent):
                index = self.ids.index(event.target)
                health = item.held_health
                if health is None:
                    worn = (time_s - event.time_s) / event.time_to_failure_s
                    health = max(1 - worn**event.shape, event.lowest_health, 0.0)
                stations.health[index] = min(stations.health[index], health)
                sensed = 1 - event.sensor_visibility * (1 - health)
                stations.sensed_health[index] = min(stations.sensed_health[index], sensed)
                if health <= event.failure_health + EPS:
                    down[index] = event.type
            elif isinstance(event, BackhaulEvent):
                stations.backhaul_factor[self.ids.index(event.target)] *= event.capacity_factor
        for index, bs_id in enumerate(self.ids):
            failed = stations.mode[index] == BSMode.FAILED
            if index in down:
                stations.health[index] = 0.0
                if not failed:
                    stations.mode[index] = BSMode.FAILED
                    stations.wake_remaining_s[index] = 0.0
                    log.append(LogEntry(time_s, "bs_failed", bs_id, down[index]))
            elif failed:
                stations.mode[index] = BSMode.ACTIVE
                log.append(LogEntry(time_s, "bs_restored", bs_id))
        return log

    def traffic_multiplier(self, position: FloatArray) -> FloatArray:
        factor = np.ones(len(position))
        for item in self.tracked:
            event = item.event
            if not item.started or not isinstance(event, TrafficEvent):
                continue
            if event.center is None or event.radius_m is None:
                factor *= event.factor
            else:
                offset = position - [event.center.x_m, event.center.y_m]
                factor[np.hypot(*offset.T) <= event.radius_m] *= event.factor
        return factor

    def interferers(self) -> list[InterferenceEvent]:
        return [
            i.event for i in self.tracked if i.started and isinstance(i.event, InterferenceEvent)
        ]

    def forget_future(self, stations: BaseStations) -> None:
        """Remove everything an observer at the current time could not know."""
        self.tracked = [i for i in self.tracked if i.started]
        for item in self.tracked:
            item.event = item.event.model_copy(update={"duration_s": None})
            if isinstance(item.event, DegradationEvent):
                item.held_health = float(stations.health[self.ids.index(item.event.target)])


def begin_wake(stations: BaseStations, index: int, time_s: float) -> list[LogEntry]:
    if stations.mode[index] != BSMode.SLEEPING:
        return []
    stations.mode[index] = BSMode.WAKING
    stations.wake_remaining_s[index] = stations.wake_delay_s[index]
    return [LogEntry(time_s, "bs_waking", stations.ids[index])]
