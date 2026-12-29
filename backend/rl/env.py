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
    unified controller, relative to a network that meets every target at no cost, divided by 100.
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
        self.best = 100 * (self.weights.quality + self.weights.critical + self.weights.coverage)

    def reset(
        self, *, seed: int | None = None, options: dict[str, Any] | None = None
    ) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
        super().reset(seed=seed)
        config = random_conditions(self.base, FIRST_SEED + int(self.np_random.integers(2**31)))
        self.loop = ControlLoop(SimulationEngine(config))
        self.encoder = Encoder(config)
        self._advance()
        return self._view(), {}

    def step(self, action: int) -> tuple[dict[str, np.ndarray], float, bool, bool, dict[str, Any]]:
        self.loop.perform(self.encoder.actions(int(action)))
        reward = (self._advance() - self.best) / 100
        if action:
            reward -= self.weights.command / 100
        # The end of a run is only a time limit, not a final state
        return self._view(), reward, False, self.loop.engine.finished, {}

    def _advance(self) -> float:
        rows: list[Any] = []
        while len(rows) < INTERVAL_S and not self.loop.engine.finished:
            sample = self.loop.step()
            if sample is not None:
                self.encoder.update(observation(sample))
                rows.append(sample.network)
        return score({k: [r[k][0] for r in rows] for k in rows[0]}, self.weights)

    def _view(self) -> dict[str, np.ndarray]:
        view = self.encoder.view()
        return {
            "stations": view.stations.astype(np.float32),
            "mask": view.mask.astype(np.int8),
        }
