"""Checks the twin against reality: forecast now, compare when the time has come."""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from backend.controllers.base import Observation
from backend.simulation.units import FloatArray

from .counterfactual import Option, Outcome, evaluate
from .state_manager import StateManager

COMMANDED = ("tx_power_dbm", "cell_offset_db", "backhaul_relay")


@dataclass(frozen=True)
class TwinSettings:
    seed: int = 7919
    horizon_s: float = 30.0  # of a what-if evaluation
    futures: int = 8
    check_horizon_s: float = 10.0
    check_futures: int = 4
    checks: int = 3  # the error is the mean of this many
    max_error: float = 0.1  # above: degraded
    recovered_error: float = 0.07  # below: in step again


@dataclass(frozen=True)
class Check:
    """One comparison of a forecast with what happened. Errors are fractions between 0 and 1."""

    time_s: float
    load_error: float  # mean over stations, share of radio resources
    throughput_error: float  # relative
    qos_error: float  # share of devices
    persistence_load_error: float  # of assuming that the load of the last period continues

    @property
    def error(self) -> float:
        return (self.load_error + self.throughput_error + self.qos_error) / 3


@dataclass
class _Forecast:
    due_s: float
    outcome: Outcome
    before: FloatArray | None
    commands: list[Any]


class DigitalTwin:
    """Follows the network, judges its own accuracy and evaluates actions."""

    def __init__(self, state: StateManager, settings: TwinSettings | None = None) -> None:
        self.state = state
        self.settings = settings or TwinSettings()
        self.checks: list[Check] = []
        self.degraded = False
        self.forecasts = 0
        self._recent: deque[Check] = deque(maxlen=self.settings.checks)
        self._forecast: _Forecast | None = None
        self._load: list[FloatArray] = []
        self._network: list[tuple[float, float]] = []

    # --- following ------------------------------------------------------------------------

    def observe(self, seen: Observation, forecast: bool = True) -> Check | None:
        """Take in one telemetry sample. Returns a check when a forecast was due.

        `forecast=False` postpones the next forecast, which is the expensive part.
        """
        self.state.sync(seen)
        self._load.append(np.asarray(seen.base_stations["resource_utilisation"]))
        self._network.append(
            (seen.network["throughput_mbps"][0], seen.network["qos_satisfied_ratio"][0])
        )
        commands = self._commands(seen)
        check = None
        if self._forecast is not None:
            if commands != self._forecast.commands:
                self._forecast = None  # someone has intervened: the forecast has no counterpart
            elif seen.time_s + 1e-9 < self._forecast.due_s:
                return None
            else:
                check = self._compare(seen.time_s, self._forecast)
        if not forecast:
            self._forecast = None
            del self._load[:-10], self._network[:-10]
            return check
        load = np.mean(self._load, axis=0)
        self._load, self._network = [], []
        [outcome] = evaluate(
            self.state, [Option("as is")], self.settings.check_horizon_s,
            self.settings.check_futures,
        )  # fmt: skip
        due = seen.time_s + self.settings.check_horizon_s
        self._forecast = _Forecast(due, outcome, load, commands)
        self.forecasts += 1
        return check

    def _commands(self, seen: Observation) -> list[Any]:
        table = seen.base_stations
        parts = [list(table[name]) for name in COMMANDED]
        return [*parts, [s in ("sleeping", "waking") for s in table["state"]]]

    def _compare(self, time_s: float, forecast: _Forecast) -> Check:
        load = np.mean(self._load, axis=0)
        throughput, qos = np.mean(self._network, axis=0)
        predicted = forecast.outcome
        delivered = predicted.mean("throughput_mbps")
        gap = abs(delivered - throughput) / max(delivered, throughput, 1e-9)
        check = Check(
            time_s=time_s,
            load_error=float(np.abs(predicted.station_load.mean(axis=0) - load).mean()),
            throughput_error=float(gap),
            qos_error=abs(predicted.mean("qos_satisfied_ratio") - float(qos)),
            persistence_load_error=float(np.abs(forecast.before - load).mean())
            if forecast.before is not None
            else float("nan"),
        )
        self.checks.append(check)
        self._recent.append(check)
        self._judge()
        return check

    # --- judgement ------------------------------------------------------------------------

    def _judge(self) -> None:
        if self.error is not None:
            limit = self.settings.recovered_error if self.degraded else self.settings.max_error
            self.degraded = self.error > limit
        self.state.recalibrating = self.degraded  # newer samples then count for more

    @property
    def error(self) -> float | None:
        """Mean error of the last checks; None before the first one."""
        return float(np.mean([c.error for c in self._recent])) if self._recent else None

    @property
    def confidence(self) -> float:
        """1 without any error, 0.5 at the limit for being degraded, 0 from twice that limit on.

        A scale for decisions, not a probability. 0 until the first check.
        """
        if self.error is None:
            return 0.0
        return float(np.clip(1 - self.error / (2 * self.settings.max_error), 0, 1))

    def describe(self) -> dict[str, Any]:
        return {
            "time_s": self.state.time_s,
            "error": self.error,
            "max_error": self.settings.max_error,
            "confidence": self.confidence,
            "degraded": self.degraded,
            "checks": [{**asdict(c), "error": c.error} for c in self.checks],
        }

    def evaluate(
        self,
        options: list[Option],
        horizon_s: float | None = None,
        assumed_failures: dict[str, float] | None = None,
    ) -> list[Outcome]:
        horizon = horizon_s or self.settings.horizon_s
        return evaluate(self.state, options, horizon, self.settings.futures, assumed_failures)
