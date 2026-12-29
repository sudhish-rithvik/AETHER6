# Architecture

## Target

```text
Simulator -> Telemetry -> Digital twin -> Prediction -> Candidate actions
    ^                                                          |
    |                                                          v
Verification <- Execution <- Decision <- Risk and confidence <- Counterfactual evaluation
```

Only the first two boxes exist (Phase 1). The packages for the others contain a docstring that
names their phase, and no code.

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
`set_resource_fraction`, `set_cell_offset`, `inject`) are the only way to act on the network, and
they reject out-of-range values. `clone()` returns an isolated copy for counterfactual runs.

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
| 10 | NetworkX, SciPy, SimPy and pandas are not dependencies yet | Nothing in Phase 1 needs them |

Decisions 8 and 9 were changed after inspecting results; the earlier values are recorded here
because they affect comparability.
