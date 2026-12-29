"""What every controller has in common: what it may see, what it may do, and how it is run."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from backend.simulation.config import SimulationConfig
from backend.simulation.engine import SimulationEngine
from backend.simulation.telemetry import Table, TelemetrySample

ActionKind = Literal["set_tx_power", "set_cell_offset", "relay_backhaul", "wake", "sleep"]


@dataclass(frozen=True)
class Observation:
    """Telemetry without the ground truth, so that no controller can use it by accident."""

    time_s: float
    network: Table
    base_stations: Table
    devices: Table


def observation(sample: TelemetrySample) -> Observation:
    return Observation(sample.time_s, sample.network, sample.base_stations, sample.devices)


@dataclass(frozen=True)
class Action:
    kind: ActionKind
    station: str
    value: float | str | None
    reason: str
    incident: int | None = None


@dataclass
class Incident:
    id: int
    kind: str
    station: str
    opened_s: float
    evidence: str
    closed_s: float | None = None


@dataclass(frozen=True)
class ActionRecord:
    time_s: float
    kind: str
    station: str
    value: float | str | None
    reason: str
    incident: int | None
    outcome: str  # "applied", or why the network refused it


class Controller(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def incidents(self) -> list[Incident]: ...

    def decide(self, observation: Observation) -> list[Action]: ...


@dataclass
class ControlLoop:
    """Runs an engine with an optional controller, which acts after every telemetry sample.

    Actions take effect on the next tick. Several commands may be given at once; each is applied
    or refused on its own.
    """

    engine: SimulationEngine
    controller: Controller | None = None
    actions: list[ActionRecord] = field(default_factory=list)

    @property
    def incidents(self) -> list[Incident]:
        return self.controller.incidents if self.controller else []

    def step(self) -> TelemetrySample | None:
        sample = self.engine.step()
        if sample is not None and self.controller is not None:
            self.perform(self.controller.decide(observation(sample)))
        return sample

    def perform(self, actions: list[Action]) -> None:
        self.actions += [self._apply(action) for action in actions]

    def _apply(self, action: Action) -> ActionRecord:
        outcome = "applied"
        try:
            execute(self.engine, action)
        except ValueError as error:
            outcome = f"refused: {error}"
        return ActionRecord(
            self.engine.time_s,
            action.kind,
            action.station,
            action.value,
            action.reason,
            action.incident,
            outcome,
        )


def execute(engine: SimulationEngine, action: Action) -> None:
    station, value = action.station, action.value
    if action.kind == "relay_backhaul":
        engine.relay_backhaul(station, None if value is None else str(value))
    elif action.kind == "wake":
        engine.wake_station(station)
    elif action.kind == "sleep":
        engine.sleep_station(station)
    elif value is None:
        raise ValueError(f"{action.kind} needs a value")
    elif action.kind == "set_tx_power":
        engine.set_tx_power(station, float(value))
    else:
        engine.set_cell_offset(station, float(value))


CONTROLLERS = ("none", "reactive", "energy", "unified", "aether6")


def make_controller(name: str, config: SimulationConfig) -> Controller | None:
    from .reactive import ReactiveController

    if name == "none":
        return None
    if name == "reactive":
        return ReactiveController(config)
    if name == "energy":
        from .energy import EnergyRules

        return EnergyRules(config)
    if name in ("unified", "aether6"):
        from .energy import EnergySettings
        from .unified import UnifiedController, UnifiedSettings

        saving = EnergySettings() if name == "aether6" else None
        return UnifiedController(config, UnifiedSettings(energy=saving))
    raise ValueError(f"unknown controller {name!r}; choose from {', '.join(CONTROLLERS)}")
