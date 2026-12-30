"""The simulated network as a Gymnasium environment (needs `uv sync --extra rl`)."""

from __future__ import annotations

from typing import Any

import gymnasium as gym
import numpy as np

from backend.controllers.base import ControlLoop, observation
from backend.controllers.risk import Weights
from backend.intelligence.datasets import random_conditions
from backend.simulation.config import SimulationConfig
from backend.simulation.engine import SimulationEngine

from .encoding import FEATURES, INTERVAL_S, Encoder, action_count, score

FIRST_SEED = 100_000  # training scenarios; far from the seeds used in experiments


class NetworkEnv(gym.Env[dict[str, np.ndarray], int]):
    """One step is one decision and the 10 s that follow. The reward is the objective of the
    unified controller minus what the same scenario yields without control, in units of 10 points.

    Faults, traffic and movement do not depend on the actions, so the subtraction leaves the best
    policy unchanged. It removes the difference between easy and hard scenarios, which is many
    times larger than the effect of one command.
    """

    metadata: dict[str, Any] = {"render_modes": []}  # noqa: RUF012  # defined so by Gymnasium

    def __init__(self, base: SimulationConfig, weights: Weights | None = None) -> None:
        self.base, self.weights = base, weights or Weights()
        n = len(base.base_station_ids)
        self.observation_space = gym.spaces.Dict(
            {
                "stations": gym.spaces.Box(-np.inf, np.inf, (n, len(FEATURES)), np.float32),
                "mask": gym.spaces.MultiBinary(action_count(n)),
            }
        )
        self.action_space = gym.spaces.Discrete(action_count(n))

    def reset(
        self, *, seed: int | None = None, options: dict[str, Any] | None = None
    ) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
        super().reset(seed=seed)
        config = random_conditions(self.base, FIRST_SEED + int(self.np_random.integers(2**31)))
        self.loop = ControlLoop(SimulationEngine(config))
        self.untouched = SimulationEngine(config)
        self.encoder = Encoder(config)
        self._advance()
        return self._view(), {}

    def step(self, action: int) -> tuple[dict[str, np.ndarray], float, bool, bool, dict[str, Any]]:
        self.loop.perform(self.encoder.actions(int(action)))
        reward = self._advance()
        if action:
            reward -= self.weights.command
        # The end of a run is only a time limit, not a final state
        return self._view(), reward / 10, False, self.loop.engine.finished, {}

    def _advance(self) -> float:
        rows: list[Any] = []
        plain: list[Any] = []
        while len(rows) < INTERVAL_S and not self.loop.engine.finished:
            sample, other = self.loop.step(), self.untouched.step()
            if sample is not None and other is not None:
                self.encoder.update(observation(sample))
                rows.append(sample.network)
                plain.append(other.network)
        ours, theirs = (
            score({k: [r[k][0] for r in part] for k in part[0]}, self.weights)
            for part in (rows, plain)
        )
        return ours - theirs

    def _view(self) -> dict[str, np.ndarray]:
        view = self.encoder.view()
        return {
            "stations": view.stations.astype(np.float32),
            "mask": view.mask.astype(np.int8),
        }
