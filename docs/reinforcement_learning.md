# Reinforcement learning

**Status: no usable trained policy exists.** The environment, both algorithms and the controller work and
are tested. A first full training failed. Its cause was found and corrected, and the second training was
stopped early on 2026-12-30, before a policy was saved. A labelled [placeholder](#placeholder) fills
the gap. Learned policies are not a default anywhere.

## Problem

`backend/rl/env.py` is a [Gymnasium](https://gymnasium.farama.org) environment. One step is one
decision and the 10 s that follow.

| Part | Content |
|---|---|
| Observation | 18 values per station from telemetry: state, load, health and their trends, power, handover bias, backhaul, relays, and how its devices fare |
| Actions | Nothing, or one of nine commands to one station: sleep, wake, shift devices, move all devices, undo, relay, undo relay, more power, nominal power. Impossible ones are masked |
| Reward | The objective of the [unified controller](unified_controller.md), minus what the same scenario yields without control, in units of 10 points |
| Training scenarios | Random faults, and demand from a quiet night to overload; seeds from 100 000 up |

The same small network scores every station from its own state, the mean of its three nearest neighbours
and the mean of all, so the order of the stations does not matter.

## Algorithms

Double DQN and PPO, written in PyTorch (`backend/rl/train.py`). A trained policy is stored as plain
arrays and runs with NumPy alone.

## Placeholder

`--controller placeholder` is **not a trained model**. Its weights are zero, so it always chooses to do
nothing. It goes through the same code as a trained policy and keeps the command line, the dashboard and
the benchmark usable from end to end. Reports call it "Placeholder (untrained)", and its results are those
of no control. `dqn` and `ppo` refuse to run without a trained file, so the placeholder cannot be mistaken
for them.

## First training: failed

Three seeds per algorithm, 200 000 decisions each. Compared with the fixed rules on seeds 101 to 116
under random conditions, measured on 2026-12-30:

| Policy | Quality target met, points | Data lost, points | Power, W |
|---|---|---|---|
| PPO, seed 1 | +0.02 [-0.23, +0.28] | +0.11 [-0.01, +0.22] | **+200** [+132, +267] |
| PPO, seed 2 | +0.25 [-0.02, +0.52] | +0.12 [-0.01, +0.26] | **+194** [+130, +258] |
| PPO, seed 3 | -0.07 [-0.46, +0.32] | **+0.23** [+0.08, +0.38] | **+189** [+127, +250] |
| DQN, seed 1 | **-0.73** [-1.40, -0.07] | **+0.79** [+0.11, +1.47] | +49 [-24, +122] |
| DQN, seed 2 | **-0.61** [-1.06, -0.16] | **+0.51** [+0.13, +0.88] | +45 [-38, +128] |
| DQN, seed 3 | **-0.56** [-0.98, -0.15] | **+0.47** [+0.18, +0.76] | +44 [-51, +140] |

Bold: the interval excludes zero, always to the disadvantage of the policy. PPO mostly learned to raise
every station to full power.

**Cause.** On the very reward they were trained on, all six did worse than doing nothing. So this says
that the training failed, not that learning cannot help.

- The reward was the plain objective. It varies between random scenarios far more than one command can
  change it, so the effect of a command was lost in the noise.
- Both algorithms began with constant random commands and learned to act in a network that they had
  disturbed themselves.

**Correction.** The reward is now the difference to the same scenario without control. Faults, traffic
and movement do not depend on the actions, so this leaves the best policy unchanged. PPO also starts with a
strong preference for doing nothing, and 80 % of DQN's random actions are "nothing".

## Second training: stopped

A short trial of 40 000 decisions with the correction, one seed:

- **PPO** learned to do nothing at all, which earns exactly 0. The weight that keeps it exploring was
  then raised back from 0.003 to 0.01.
- **DQN** was still improving when the trial ended, from -61 to -3 per run while exploring. On 24 unseen
  scenarios it earned -3.5 ± 9.4, so neither better nor worse than no control.

The full second training was stopped after about 70 000 of 200 000 decisions of its first round.

**There may be little to gain.** On the same 24 scenarios and the same reward, the fixed rules earned
+1.4 ± 3.0 and Aether6 +2.3 ± 3.5. In most random scenarios little needs healing, while wrong commands
are expensive. Training on hard scenarios only would be the next thing to try.

## Training it later

```bash
uv sync --all-extras
uv run --no-sync aether6 train-rl --config configs/default.yaml --duration 500 --algorithm ppo
uv run --no-sync aether6 train-rl --config configs/default.yaml --duration 500 --algorithm dqn
uv run --no-sync aether6 run --config configs/default.yaml --controller ppo
```

Expect about an hour for both side by side on an Apple M5; one that is interrupted starts over. The policy
is saved to `models/rl/`, which is not in Git, and then appears on the Experiments page. For a fair
judgement train several seeds (`--seed`, with another `--out` for each), choose on seeds 101 to 116, and
copy the chosen file to `models/rl/ppo.npz` or `dqn.npz`. The bar to clear is in
[expected benchmarks](expected_benchmarks.md#reinforcement-learning).
