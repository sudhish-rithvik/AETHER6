# Architecture

## The loop

```text
Simulator -> Telemetry -> Digital twin -> Prediction -> Candidate actions
    ^                                                          |
    |                                                          v
Verification <- Execution <- Decision <- Risk and confidence <- Counterfactual evaluation
```

The unified controller goes through all of these steps. The baselines skip some: the fixed rules go
from telemetry straight to execution. "Prediction" in the controller is the twin itself and the failure
rate seen at each health reading; the learned models are shown on the dashboard only, because none did
better.

## Simulator (`backend/simulation`)

| Module | Responsibility |
|---|---|
| `config` | Validated, immutable configuration; YAML loading |
| `topology`, `mobility`, `traffic` | Environment: sites, buildings, movement, demand |
| `channel` | Path loss, shadowing, line of sight, SINR, link rate |
| `base_station`, `user_equipment` | State arrays; cell association and handover |
| `scheduler`, `energy` | Resource sharing, latency estimate, power |
| `failure_injection` | Applies scheduled and manual events |
| `engine` | Owns the state, orders the steps, exposes the controls |
| `telemetry`, `metrics`, `recorder` | Observation, run-level metrics, files |

Order of one tick: events, wake-ups, movement, propagation, association, traffic, SINR, scheduling
and backhaul, queues and latency, energy, telemetry.

The controls on `SimulationEngine` (`sleep_station`, `wake_station`, `set_tx_power`,
`set_resource_fraction`, `set_cell_offset`, `relay_backhaul`, `inject`) are the only way to act on the network, and
they reject out-of-range values. `clone()` returns an isolated copy for counterfactual runs.

## Controllers and experiments

`controllers/base` defines what a controller may see (`Observation`, without ground truth) and do
(`Action`), and runs it in a `ControlLoop`. The command line, the server and the experiments all use
that same loop. `controllers/incidents` detects and `controllers/reactive` responds; see
[self-healing](self_healing.md). `experiments/compare` runs controllers on equal seeds.

## Prediction (`backend/intelligence`)

`datasets` runs random scenarios in parallel and labels them, `features` turns telemetry into inputs,
`training` compares the models with the metrics in `evaluation`, and `registry` saves them and
predicts live. Training and live prediction share `features`. See [prediction](prediction.md).

## Digital twin (`backend/digital_twin`)

`state_manager` rebuilds the network from observations, `counterfactual` runs options in several
possible futures, and `synchronization` compares forecasts with reality. The twin reuses the
simulator's engine with estimated conditions in place of the fault injector. See
[digital twin](digital_twin.md).

## Unified controller (`backend/controllers/unified.py`, `risk.py`, `energy.py`)

Owns a digital twin, tries its options there and scores them (`risk.py`). It implements the same
`Controller` protocol as the baselines, so the control loop, the experiments and the server treat all
of them alike. See [unified controller](unified_controller.md). `variants.py` names the baselines and
the versions with one part removed.

## Reinforcement learning (`backend/rl`)

`env` wraps the simulator as a Gymnasium environment, `train` contains DQN and PPO, and `policy` runs a
trained network with NumPy alone, as one more `Controller`. `encoding` defines what a policy sees and
does, for training and use alike. See [reinforcement learning](reinforcement_learning.md).

## Benchmark (`backend/experiments`)

`benchmark` runs a plan from `configs/experiments` in parallel processes, `statistics` pairs the runs by
seed, and `report` and `figures` write the result. `horizon`, `shift` and `twin_accuracy` are single
studies. See the [protocol](experiment_protocol.md).

## Integrations (`backend/integrations`)

Optional, and never imported by the core. See [NVIDIA integration](nvidia_integration.md).

## Server (`backend/app`)

`service` runs one simulation in a background thread and is the only code that touches its engine;
a lock separates API calls from ticks. `api/routes` and `api/streams` expose it, and `database`
stores scenarios and runs in SQLite. The live streams poll the service at a fixed rate, so a slow
browser skips frames instead of slowing the simulation down.

## Dashboard (`frontend`)

React and TypeScript. One store (`stores/network`) is fed by the WebSocket streams, and every
page reads from it. `visualization/NetworkMap` draws the map: a canvas for the signal, buildings and
devices, and SVG for the stations, which can be used with the keyboard and by screen readers. No
page shows a feature that does not exist yet.

## Decisions

| # | Decision | Reason |
|---|---|---|
| 1 | Fixed time step instead of SimPy | Every device changes on every tick, so an event queue adds overhead and no accuracy |
| 2 | One NumPy array per attribute instead of one object per device | Speed, and cheap state copies for the digital twin |
| 3 | One random generator per process, with draws that do not depend on controller actions | Two controllers can be compared on identical movement, traffic and fading |
| 4 | `clone(reseed=..., forget_future=True)` for twins | A plain clone replays the exact future. Evaluating actions on it would be cheating, and would inflate results |
| 5 | Ground truth is stored apart from telemetry | Prevents label leakage into model features |
| 6 | Devices find a new cell by themselves after a failure | Real terminals do. Without it, every self-healing controller would look better than it is |
| 7 | A failed site is charged its sleep power | Otherwise an outage would count as an energy saving |
| 8 | Handover is decided on the first tick a neighbour is 3 dB better | Real networks decide in well under a second. Waiting one more 1 s tick caused about 1 % outage for the fastest devices, an artefact that later controllers could have "fixed" |
| 9 | Default demand loads cells to roughly 13-28 % | The first default (about 600 Mbit/s) saturated the network, so "normal" operation was already congested |
| 10 | NetworkX, SimPy and pandas are not dependencies | Nothing needs them |
| 11 | SQLite in one file | A single local user; nothing to install or operate |
| 12 | A single live simulation at a time in the server | Enough for one user. Experiments run next to it in processes of their own |
| 13 | A 2D map, no 3D view | It shows everything measured so far. 3D would cost much and explain little |
| 14 | Small components of our own instead of shadcn/ui | The interface needs five of them |
| 15 | The reactive baseline was tuned until each response was at least defensible | A weak baseline would flatter every later controller |
| 16 | Models are stored with skops instead of pickle | Loading a pickle can run any code |
| 17 | PyTorch is optional | Only the recurrent models need it, and they were not better |
| 18 | Predictions are calculated when a viewer asks, outside the simulation's lock | They take about 37 ms, against 3 ms for a simulated second |
| 19 | The twin is built from telemetry instead of cloning the simulator | A clone knows hidden health and the exact shadowing of every link, so its what-ifs would look better than they could be. Replaces decision 4 for all controllers |
| 20 | The live twin makes at most one forecast per real second | Its checks slowed a run at 50x speed down to 15x. Experiments keep every check |
| 21 | Overload failures exist in the simulator, but only on request, and the twin does not know the rule | Cascades need a cause. Giving the twin the exact rule would flatter it |
| 22 | The fixed rules are always one of the options, and take over when the twin is out of step | The controller then has a sound default instead of doing nothing |
| 23 | Experiments write one line per finished run to a file, and the database only keeps an index | An interruption costs one run, and the server and the command line share one format |
| 24 | The reward for learned policies is the difference to the same scenario without control | The first training used the plain objective. Its variation between scenarios was far larger than the effect of a command, and the policies did worse than nothing |

Decisions 8 and 9 were changed after inspecting results; the earlier values are recorded here
because they affect comparability.
