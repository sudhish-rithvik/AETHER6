"""Recurrent models (GRU, LSTM). Optional: needs `uv sync --extra deep`."""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from typing import Any

import numpy as np

from backend.simulation.units import FloatArray

from .datasets import Run
from .features import WINDOW

THINNING = 2  # every second sample of the window


def available() -> bool:
    return importlib.util.find_spec("torch") is not None


def windows(run: Run, times: np.ndarray, stations: np.ndarray) -> FloatArray:
    """(sample, step, channel); `times` are the last samples of the windows."""
    steps = np.arange(-WINDOW + 1, 1)[::-THINNING][::-1]
    return run.data[times[:, None] + steps[None], stations[:, None]]


class SequenceModel:
    """One recurrent layer and a linear output; trained with early stopping on validation data."""

    def __init__(
        self, cell: str, outputs: int, classify: bool, seed: int = 0, device: str = "cpu"
    ) -> None:
        self.cell, self.outputs, self.classify, self.seed = cell, outputs, classify, seed
        self.device = device

    def fit(
        self,
        x: FloatArray,
        y: FloatArray,
        x_validation: FloatArray,
        y_validation: FloatArray,
        epochs: int = 12,
        hidden: int = 48,
    ) -> SequenceModel:
        import torch
        from torch import nn

        torch.manual_seed(self.seed)
        self.mean = x.mean(axis=(0, 1))
        self.scale = x.std(axis=(0, 1)) + 1e-6
        kind = {"gru": nn.GRU, "lstm": nn.LSTM}[self.cell]
        layer = kind(x.shape[2], hidden, batch_first=True)
        head = nn.Linear(hidden, self.outputs)
        self.net = nn.ModuleDict({"layer": layer, "head": head}).to(self.device)
        optimiser = torch.optim.Adam(self.net.parameters(), lr=2e-3)
        loss: Callable[..., Any] = nn.BCEWithLogitsLoss() if self.classify else nn.L1Loss()
        inputs, target = self._tensor(x), self._plain(y)
        check, check_y = self._tensor(x_validation), self._plain(y_validation)
        generator = torch.Generator().manual_seed(self.seed)
        best, best_state, bad = np.inf, None, 0
        for _ in range(epochs):
            self.net.train()
            for batch in torch.randperm(len(inputs), generator=generator).split(256):
                optimiser.zero_grad()
                loss(self._forward(inputs[batch]), target[batch]).backward()
                nn.utils.clip_grad_norm_(self.net.parameters(), 1.0)
                optimiser.step()
            self.net.eval()
            with torch.no_grad():
                value = float(loss(self._forward(check), check_y))
            if value < best - 1e-5:
                best, bad = value, 0
                best_state = {k: v.clone() for k, v in self.net.state_dict().items()}
            else:
                bad += 1
                if bad == 3:
                    break
        assert best_state is not None
        self.net.load_state_dict(best_state)
        return self

    def predict(self, x: FloatArray) -> FloatArray:
        """Probabilities for a classifier, values otherwise; (sample, output)."""
        import torch

        self.net.eval()
        with torch.no_grad():
            out = torch.cat([self._forward(part) for part in self._tensor(x).split(8192)])
            out = torch.sigmoid(out) if self.classify else out
        return np.asarray(out.cpu().numpy(), dtype=float)

    def _tensor(self, x: FloatArray) -> Any:
        return self._plain((x - self.mean) / self.scale)

    def _plain(self, x: FloatArray) -> Any:
        import torch

        return torch.as_tensor(np.asarray(x, dtype=np.float32), device=self.device)

    def _forward(self, x: Any) -> Any:
        states, _ = self.net["layer"](x)
        return self.net["head"](states[:, -1])
