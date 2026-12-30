"""DQN and PPO with action masking, small enough to train on a laptop's CPU."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from typing import Any

import gymnasium as gym
import numpy as np
import torch
from gymnasium.vector import AsyncVectorEnv, AutoresetMode
from torch import nn

from backend import __version__
from backend.simulation.config import SimulationConfig
from backend.simulation.engine import SimulationEngine
from backend.simulation.recorder import git_commit

from .encoding import FEATURES, KINDS, Encoder
from .env import NetworkEnv
from .policy import FOLDER, Policy

Batch = dict[str, torch.Tensor]


@dataclass(frozen=True)
class Settings:
    steps: int = 200_000  # decisions, over all parallel environments
    envs: int = 16
    hidden: int = 64
    gamma: float = 0.93  # an effect counts half after about 100 s
    seed: int = 0


@dataclass(frozen=True)
class PPO:
    rollout: int = 40
    epochs: int = 4
    minibatch: int = 160
    lr: float = 5e-4
    clip: float = 0.2
    gae: float = 0.9
    entropy: float = 0.01
    restraint: float = 5.0  # head start of "do nothing" in the logits, so it is chosen ~85 %


@dataclass(frozen=True)
class DQN:
    memory: int = 100_000
    batch: int = 128
    lr: float = 3e-4
    warmup: int = 4_000
    explore: float = 0.5  # share of the training over which random actions fade out
    least_random: float = 0.05
    idle: float = 0.8  # share of "do nothing" among the random actions
    updates: int = 4  # per round of all environments
    target_rate: float = 0.005


class Network(nn.Module):
    """Same computation as `Policy.scores`; with `value`, one number for the whole network."""

    def __init__(self, neighbours: np.ndarray, hidden: int, value: bool = False) -> None:
        super().__init__()
        self.first = nn.Linear(len(FEATURES), hidden)
        self.second = nn.Linear(3 * hidden, hidden)
        self.nothing = nn.Linear(hidden, 1)
        self.actions = None if value else nn.Linear(hidden, len(KINDS))
        self.near: torch.Tensor
        self.register_buffer("near", torch.as_tensor(neighbours, dtype=torch.float32))
        last = self.nothing if self.actions is None else self.actions
        for layer in (last, self.nothing):
            nn.init.orthogonal_(layer.weight, 0.01)
            nn.init.zeros_(layer.bias)

    def forward(self, stations: torch.Tensor) -> torch.Tensor:
        a = torch.tanh(self.first(stations))
        whole = a.mean(-2, keepdim=True).expand_as(a)
        b = torch.tanh(self.second(torch.cat([a, self.near @ a, whole], -1)))
        nothing = self.nothing(b.mean(-2))
        if self.actions is None:
            return torch.as_tensor(nothing.squeeze(-1))
        return torch.cat([nothing, self.actions(b).flatten(-2)], -1)

    def policy(self, algorithm: str) -> Policy:
        weights = {k: v.detach().numpy().astype(float) for k, v in self.state_dict().items()}
        weights.pop("near")
        return Policy(weights, algorithm)


def _tensors(seen: dict[str, np.ndarray]) -> Batch:
    return {
        "stations": torch.as_tensor(seen["stations"], dtype=torch.float32),
        "mask": torch.as_tensor(seen["mask"], dtype=torch.bool),
    }


def _masked(scores: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
    return scores.masked_fill(~mask, -1e9)


class _Worlds:
    """Parallel environments that restart by themselves; keeps the returns of finished runs."""

    def __init__(self, base: SimulationConfig, s: Settings) -> None:
        make: list[Callable[[], gym.Env[Any, Any]]] = [partial(NetworkEnv, base)] * s.envs
        self.envs = AsyncVectorEnv(make, autoreset_mode=AutoresetMode.SAME_STEP)
        first, _ = self.envs.reset(seed=s.seed * 1000)
        self.now = _tensors(first)
        self.running, self.finished = np.zeros(s.envs), list[float]()

    def step(self, action: torch.Tensor) -> tuple[Batch, torch.Tensor, torch.Tensor]:
        """Returns the observation after the step (also at the end of a run), reward and end."""
        seen, reward, _, ended, info = self.envs.step(action.numpy())
        after = {k: np.array(v) for k, v in seen.items()}
        for i in np.flatnonzero(ended):
            for key in after:
                after[key][i] = info["final_obs"][i][key]
        self.running += reward
        self.finished += [float(v) for v in self.running[ended]]
        self.running[ended] = 0
        self.now = _tensors(seen)
        return (
            _tensors(after),
            torch.as_tensor(reward, dtype=torch.float32),
            torch.as_tensor(ended),
        )


Report = Callable[[int, list[float]], None]


def ppo(worlds: _Worlds, near: np.ndarray, s: Settings, h: PPO, report: Report) -> Network:
    actor, critic = Network(near, s.hidden), Network(near, s.hidden, value=True)
    nn.init.constant_(actor.nothing.bias, h.restraint)
    parameters = [*actor.parameters(), *critic.parameters()]
    optimiser = torch.optim.Adam(parameters, h.lr)
    rounds = s.steps // (s.envs * h.rollout)
    for k in range(rounds):
        for group in optimiser.param_groups:
            group["lr"] = h.lr * (1 - k / rounds)
        rows: list[Batch] = []
        with torch.no_grad():
            for _ in range(h.rollout):
                now = worlds.now
                logits = _masked(actor(now["stations"]), now["mask"])
                chance = torch.distributions.Categorical(logits=logits)
                action = chance.sample()
                after, reward, ended = worlds.step(action)
                rows.append(
                    {**now, "action": action, "log": chance.log_prob(action),
                     "value": critic(now["stations"]), "next": critic(after["stations"]),
                     "reward": reward, "ended": ended}
                )  # fmt: skip
            data = {key: torch.stack([r[key] for r in rows]) for key in rows[0]}
            surprise = data["reward"] + s.gamma * data["next"] - data["value"]
            advantage, running = torch.zeros_like(surprise), torch.zeros(s.envs)
            for t in reversed(range(h.rollout)):
                running = surprise[t] + s.gamma * h.gae * ~data["ended"][t] * running
                advantage[t] = running
        data["advantage"], data["return"] = advantage, advantage + data["value"]
        flat = {key: v.flatten(0, 1) for key, v in data.items()}
        for _ in range(h.epochs):
            for pick in torch.randperm(len(flat["reward"])).split(h.minibatch):
                b = {key: v[pick] for key, v in flat.items()}
                logits = _masked(actor(b["stations"]), b["mask"])
                chance = torch.distributions.Categorical(logits=logits)
                ratio = (chance.log_prob(b["action"]) - b["log"]).exp()
                gain = (b["advantage"] - b["advantage"].mean()) / (b["advantage"].std() + 1e-8)
                clipped = ratio.clamp(1 - h.clip, 1 + h.clip)
                loss = -torch.min(ratio * gain, clipped * gain).mean()
                loss = loss - h.entropy * chance.entropy().mean()
                loss = loss + 0.5 * (critic(b["stations"]) - b["return"]).pow(2).mean()
                optimiser.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(parameters, 0.5)
                optimiser.step()
        report((k + 1) * s.envs * h.rollout, worlds.finished)
    return actor


def dqn(worlds: _Worlds, near: np.ndarray, s: Settings, h: DQN, report: Report) -> Network:
    """Double DQN: one network picks the next action, a slowly following one rates it."""
    net, target = Network(near, s.hidden), Network(near, s.hidden)
    target.load_state_dict(net.state_dict())
    optimiser = torch.optim.Adam(net.parameters(), h.lr)
    memory: Batch = {}
    filled = 0
    for k in range(s.steps // s.envs):
        done = k * s.envs
        random = max(1 - done / (h.explore * s.steps), h.least_random)
        now = worlds.now
        with torch.no_grad():
            greedy = _masked(net(now["stations"]), now["mask"]).argmax(-1)
        anything = torch.multinomial(now["mask"].float(), 1).squeeze(-1)
        anything = torch.where(torch.rand(s.envs) < h.idle, 0, anything)
        action = torch.where(torch.rand(s.envs) < random, anything, greedy)
        after, reward, _ = worlds.step(action)
        row = {**now, "action": action, "reward": reward, "next": after["stations"],
               "next_mask": after["mask"]}  # fmt: skip
        if not memory:
            size = h.memory // s.envs * s.envs
            memory = {
                key: torch.zeros((size, *v.shape[1:]), dtype=v.dtype) for key, v in row.items()
            }
        at = done % len(memory["reward"])
        for key, v in row.items():
            memory[key][at : at + s.envs] = v
        filled = min(filled + s.envs, len(memory["reward"]))
        if filled >= min(h.warmup, s.steps // 4):
            for _ in range(h.updates):
                rows = torch.randint(filled, (h.batch,))
                b = {key: v[rows] for key, v in memory.items()}
                with torch.no_grad():
                    best = _masked(net(b["next"]), b["next_mask"]).argmax(-1, keepdim=True)
                    # A run ends by a time limit only, so the future always counts
                    goal = b["reward"] + s.gamma * target(b["next"]).gather(-1, best).squeeze(-1)
                value = net(b["stations"]).gather(-1, b["action"][:, None]).squeeze(-1)
                loss = nn.functional.smooth_l1_loss(value, goal)
                optimiser.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(net.parameters(), 10.0)
                optimiser.step()
                with torch.no_grad():
                    for old, new in zip(target.parameters(), net.parameters(), strict=True):
                        old.lerp_(new, h.target_rate)
        if (k + 1) % 100 == 0:
            report(done + s.envs, worlds.finished)
    return net


def train(
    base: SimulationConfig, algorithm: str, s: Settings, folder: Path = FOLDER, quiet: bool = False
) -> dict[str, Any]:
    """Trains, saves `<folder>/<algorithm>.npz` with a JSON record, and returns the record."""
    torch.manual_seed(s.seed)
    torch.set_num_threads(max((os.cpu_count() or 2) // 4, 1))  # the simulations need the rest
    encoder = Encoder(base)
    sites = SimulationEngine(base).topology.sites
    gap = np.hypot(*(sites[:, None] - sites[None]).transpose(2, 0, 1))
    encoder.near = [[int(j) for j in np.argsort(gap[i]) if j != i] for i in range(len(gap))]
    curve: list[dict[str, float]] = []
    began = time.perf_counter()

    def report(steps: int, finished: list[float]) -> None:
        if not finished:
            return
        row = {"steps": steps, "mean_return": float(np.mean(finished)), "runs": len(finished),
               "seconds": round(time.perf_counter() - began, 1)}  # fmt: skip
        finished.clear()
        curve.append(row)
        if not quiet:
            print(
                "  {steps:>8} steps  mean return {mean_return:8.3f}  {seconds:6.0f} s".format(**row)
            )

    worlds = _Worlds(base, s)
    try:
        near = encoder.neighbours()
        if algorithm == "ppo":
            net, chosen = ppo(worlds, near, s, PPO(), report), asdict(PPO())
        elif algorithm == "dqn":
            net, chosen = dqn(worlds, near, s, DQN(), report), asdict(DQN())
        else:
            raise ValueError(f"unknown algorithm {algorithm!r}")
    finally:
        worlds.envs.close()
    net.policy(algorithm).save(folder / f"{algorithm}.npz")
    record = {
        "data_kind": "simulated", "algorithm": algorithm, "settings": asdict(s),
        "hyperparameters": chosen, "configuration": base.model_dump(mode="json"), "curve": curve,
        "aether6_version": __version__, "git_commit": git_commit(),
    }  # fmt: skip
    (folder / f"{algorithm}.json").write_text(json.dumps(record, indent=1), "utf-8")
    return record
