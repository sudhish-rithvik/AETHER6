"""Named controllers for experiments: baselines, and the full system with one part taken out."""

from __future__ import annotations

from dataclasses import replace

from backend.simulation.config import SimulationConfig

from .base import CONTROLLERS, Controller, make_controller
from .energy import EnergySettings
from .incidents import Thresholds
from .reactive import ReactiveController, ReactiveSettings
from .unified import UnifiedController, UnifiedSettings

FULL = UnifiedSettings(energy=EnergySettings())


def _energy(**changes: object) -> UnifiedSettings:
    return replace(FULL, energy=replace(EnergySettings(), **changes))  # type: ignore[arg-type]


UNIFIED: dict[str, UnifiedSettings] = {
    "no-uncertainty": replace(FULL, cautious=False),  # baseline E
    "no-prediction": replace(FULL, predictive=False),
    "no-verification": replace(FULL, verify=False),
    "no-loss": replace(FULL, weights=replace(FULL.weights, loss=0.0)),
    "margin-70": _energy(reserve="none"),  # only the common load limit of 70 %
    "margin-50": _energy(reserve="margin", margin_load=0.5),
    "margin-35": _energy(reserve="margin", margin_load=0.35),
    "margin-25": _energy(reserve="margin", margin_load=0.25),
    "margin-15": _energy(reserve="margin", margin_load=0.15),
}
VARIANTS = ("predictive", *UNIFIED)
LEARNED = ("dqn", "ppo")  # need a policy trained with `aether6 train-rl`
PLACEHOLDER = "placeholder"  # stands in for a learned policy; untrained, does nothing
ALL = (*CONTROLLERS, *VARIANTS, PLACEHOLDER, *LEARNED)


def build(name: str, config: SimulationConfig) -> Controller | None:
    if name in UNIFIED:
        controller = UnifiedController(config, UNIFIED[name])
        controller.name = name
        return controller
    if name == "predictive":  # baseline C: acts on the first signs of wear, without a twin
        early = Thresholds(health_open=0.8, health_close=0.96)
        rules = ReactiveController(config, ReactiveSettings(thresholds=early))
        rules.name = name
        return rules
    if name in LEARNED:
        from backend.rl.policy import LearnedController

        return LearnedController(config, name)
    if name == PLACEHOLDER:
        from backend.rl.policy import LearnedController, placeholder

        return LearnedController(config, name, placeholder())
    return make_controller(name, config)
