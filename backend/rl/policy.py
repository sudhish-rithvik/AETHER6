"""The policy network in plain NumPy, so that a trained policy runs without PyTorch."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from backend.controllers.base import Action, Incident, Observation
from backend.simulation.config import SimulationConfig
from backend.simulation.units import BoolArray, FloatArray

from .encoding import FEATURES, INTERVAL_S, KINDS, Encoder

FOLDER = Path("models/rl")


class Policy:
    """Scores every action. One set of weights serves all stations, whatever their number."""

    def __init__(self, weights: dict[str, FloatArray], algorithm: str) -> None:
        self.w, self.algorithm = weights, algorithm

    def scores(self, stations: FloatArray, neighbours: FloatArray) -> FloatArray:
        w = self.w
        a = np.tanh(stations @ w["first.weight"].T + w["first.bias"])
        whole = np.broadcast_to(a.mean(0), a.shape)
        b = np.concatenate([a, neighbours @ a, whole], axis=1)
        b = np.tanh(b @ w["second.weight"].T + w["second.bias"])
        each = b @ w["actions.weight"].T + w["actions.bias"]
        nothing = b.mean(0) @ w["nothing.weight"].T + w["nothing.bias"]
        return np.concatenate([nothing, each.ravel()])

    def best(self, stations: FloatArray, neighbours: FloatArray, mask: BoolArray) -> int:
        return int(np.where(mask, self.scores(stations, neighbours), -np.inf).argmax())

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(path, algorithm=self.algorithm, features=np.array(FEATURES),
                 kinds=np.array(KINDS), **self.w)  # type: ignore[arg-type]  # fmt: skip

    @classmethod
    def load(cls, path: Path) -> Policy:
        if not path.is_file():
            raise ValueError(f"there is no trained policy {path}; run `aether6 train-rl`")
        with np.load(path, allow_pickle=False) as data:
            values = dict(data)
        if tuple(values.pop("features")) != FEATURES or tuple(values.pop("kinds")) != KINDS:
            raise ValueError(f"{path} was trained by another version; run `aether6 train-rl`")
        return cls(values, str(values.pop("algorithm")))


def placeholder(hidden: int = 8) -> Policy:
    """NOT a trained model. All weights are zero, so that it always prefers to do nothing.

    It keeps the place of a trained policy, so that everything around it can be used and tested. Its
    results are those of no control and say nothing about reinforcement learning.
    """
    f, k = len(FEATURES), len(KINDS)
    shapes = {"first": (hidden, f), "second": (hidden, 3 * hidden), "nothing": (1, hidden),
              "actions": (k, hidden)}  # fmt: skip
    weights: dict[str, FloatArray] = {
        f"{name}.weight": np.zeros(shape) for name, shape in shapes.items()
    }
    weights |= {f"{name}.bias": np.zeros(shape[0]) for name, shape in shapes.items()}
    weights["nothing.bias"][:] = 1.0
    return Policy(weights, "placeholder")


class LearnedController:
    """Greedy use of a trained policy, one action per interval. It keeps no incidents."""

    def __init__(self, config: SimulationConfig, name: str, policy: Policy | None = None) -> None:
        self.name = name
        self.policy = policy or Policy.load(FOLDER / f"{name}.npz")
        self.encoder = Encoder(config)
        self.incidents: list[Incident] = []

    def decide(self, observation: Observation) -> list[Action]:
        self.encoder.update(observation)
        if round(observation.time_s) % INTERVAL_S:
            return []
        view = self.encoder.view()
        return self.encoder.actions(
            self.policy.best(view.stations, self.encoder.neighbours(), view.mask)
        )
