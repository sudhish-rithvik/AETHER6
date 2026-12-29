# Reinforcement learning

**Status: the environment, both algorithms and the controller work and are tested. The evaluation is
still outstanding, so nothing here says whether learning helps.** The learned controllers are not a
default anywhere.

## Problem

`backend/rl/env.py` is a [Gymnasium](https://gymnasium.farama.org) environment. One step is one
decision and the 10 s that follow.

| Part | Content |
|---|---|
| Observation | 18 values per station from telemetry: state, load, health and their trends, power, handover bias, backhaul, relays, and how its devices fare |
| Actions | Nothing, or one of nine commands to one station: sleep, wake, shift devices, move all devices, undo, relay, undo relay, more power, nominal power. Impossible ones are masked |
| Reward | The objective of the [unified controller](unified_controller.md), relative to a network that meets every target at no cost |
| Training scenarios | Random faults, and demand from a quiet night to overload; seeds from 100 000 up |

The same small network scores every station from its own state, the mean of its three nearest neighbours
and the mean of all, so the order of the stations does not matter.

## Algorithms

Double DQN and PPO, written in PyTorch (`backend/rl/train.py`). A trained policy is stored as plain
arrays and runs with NumPy alone.

```bash
uv sync --extra rl
uv run --no-sync aether6 train-rl --config configs/default.yaml --duration 500 --algorithm ppo
uv run --no-sync aether6 run --config configs/default.yaml --controller ppo
```
