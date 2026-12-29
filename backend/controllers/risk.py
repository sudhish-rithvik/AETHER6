"""Turns predicted outcomes into one utility per option.

Everything is expressed in points: one point is one percent of all devices having their quality
target met over the horizon. That puts the inputs on a common scale before they are weighted.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from backend.digital_twin.counterfactual import Outcome
from backend.simulation.units import FloatArray


@dataclass(frozen=True)
class Weights:
    # Benefit, in points
    quality: float = 1.0  # per point of devices with their target met
    critical: float = 2.0  # per point of critical devices served
    coverage: float = 1.0  # per point of devices served at all
    loss: float = 1.0  # per point of data lost less
    latency: float = 0.2  # per 100 ms of mean latency less
    relief: float = 2.0  # per overloaded station less
    power: float = 0.01  # per watt saved
    # Cost
    command: float = 0.1  # per command given
    # Risk
    disruption: float = 0.5  # per point lost on average in the futures that get worse
    cascade: float = 2.0  # per station newly overloaded
    coverage_loss: float = 1.0
    uncertainty: float = 0.25  # per point of standard deviation between futures
    twin_error: float = 0.5  # at the error where the twin counts as out of step
    reversal: float = 0.02  # per additional handover, in percent of devices
    later_failure: float = 0.01  # per point that saving energy adds to a later failure
    # Hard limits
    max_critical_loss: float = 0.5  # points
    max_new_overloads: float = 0.25  # stations, mean over futures


@dataclass(frozen=True)
class Assessment:
    benefit: float  # expected improvement of service
    energy: float  # expected benefit from saved power
    cost: float
    risk: float
    parts: dict[str, float]  # what the risk consists of
    violation: str | None  # the hard limit that rules this option out

    @property
    def utility(self) -> float:
        return self.benefit + self.energy - self.cost - self.risk


def assess(
    branches: list[tuple[float, Outcome, Outcome]],
    weights: Weights,
    devices: int,
    commands: int,
    twin_error: float,
    trust: float = 1.0,
) -> Assessment:
    """`branches` holds (probability, outcome of the option, outcome of no action), for example
    one branch with and one without an expected failure. `twin_error` is relative to its limit,
    `trust` scales the promised benefit by how such actions have worked out before."""
    chance = np.concatenate([np.full(len(a.values), p / len(a.values)) for p, a, _ in branches])

    def change(metric: str) -> FloatArray:
        return np.concatenate([a.change(b, metric) for _, a, b in branches])

    def mean(values: FloatArray) -> float:
        return float(chance @ values)

    quality = 100 * change("qos_satisfied_ratio")
    critical = 100 * np.nan_to_num(change("critical_availability"))
    coverage = 100 * change("availability")
    overload = change("overloaded_stations")
    w = weights
    lost = 100 * np.nan_to_num(change("packet_loss_ratio"))
    slower = np.nan_to_num(change("latency_mean_ms")) / 100
    service = w.quality * quality + w.critical * critical + w.coverage * coverage
    service = service - w.loss * lost - w.latency * slower
    gain = service - w.relief * np.minimum(overload, 0)
    expected = mean(gain)
    spread = float(np.sqrt(chance @ (gain - expected) ** 2))
    parts = {
        "disruption": w.disruption * mean(np.maximum(-service, 0)),
        "cascade": w.cascade * max(mean(np.maximum(overload, 0)), 0),
        "coverage_loss": w.coverage_loss * max(-mean(coverage), 0),
        "uncertainty": w.uncertainty * spread,
        "twin_error": w.twin_error * twin_error if commands else 0.0,
        "reversal": w.reversal * 100 * max(mean(change("handovers")), 0) / devices,
    }
    violation = None
    if mean(critical) < -w.max_critical_loss:
        violation = f"critical devices would lose {-mean(critical):.1f} points of service"
    elif mean(overload) > w.max_new_overloads:
        violation = f"{mean(overload):.1f} more stations would be overloaded"
    return Assessment(
        benefit=expected * (trust if expected > 0 else 1.0),
        energy=-w.power * mean(change("power_w")),
        cost=w.command * commands,
        risk=sum(parts.values()),
        parts=parts,
        violation=violation,
    )
