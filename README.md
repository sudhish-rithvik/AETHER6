# Aether6

**Predict. Adapt. Heal.** A simulation-first research platform for self-healing, energy-aware
wireless networks.

> **Status (2026-12-30): usable, with two parts open.** What works: the network simulator, a live
> dashboard, models that predict failures and load, a digital twin, a self-healing controller that tries
> its actions in the twin and undoes them if they do not help, energy saving, planned experiments with
> statistics, and optional ray tracing with NVIDIA Sionna. **Open:** the learned policy is an untrained
> [placeholder](docs/reinforcement_learning.md#placeholder), and the final benchmark has not been run. How
> to continue is in the [roadmap](docs/development_roadmap.md#picking-it-up-again). All output is simulated. This is an exploratory,
> 6G-oriented project, not a standards-compliant 6G network.

[Run a simulation](#quick-start) · [Open the dashboard](#dashboard) · [Measured results](docs/results.md) · [Simulation limitations](docs/limitations.md)

## Quick start

Needs [uv](https://docs.astral.sh/uv/). No GPU, NVIDIA hardware or paid API is used.

```bash
make setup
make run
```

`make run` simulates 7 base stations and 150 devices for 600 s and saves the results in `runs/`.

| Command | Purpose |
|---|---|
| `uv run aether6 run --config configs/scenarios/01_base_station_failure.yaml` | Run a scenario |
| `uv run aether6 run --config configs/default.yaml --seed 7 --set radio.profile=28GHz` | Change the seed or any setting |
| `uv run aether6 run --config configs/scenarios/04_backhaul_failure.yaml --controller reactive` | Run with self-healing |
| `uv run aether6 compare --config configs/scenarios/12_failure_during_sleep.yaml --seeds 8` | Compare controllers on the same seeds |
| `uv run aether6 show-config --config configs/default.yaml` | Print every resolved setting |
| `uv run aether6 experiment configs/experiments/smoke.yaml` | Run a planned experiment and write its report; also on the Experiments page |
| `uv run aether6 horizon` / `shift` | Test an adaptive look-ahead, and the predictions while a controller acts |
| `uv run aether6 twin-accuracy` | Measure how well the digital twin foresees the effect of actions |
| `uv run aether6 ray-trace` / `export-usd` / `compute` | Optional [NVIDIA and compute tools](docs/nvidia_integration.md) |
| `make models` | Simulate training data and train the prediction models (less than 10 minutes) |
| `make test` / `make e2e` / `make lint` / `make benchmark` / `make clean` | Development tasks |

## Results so far

Measured in simulation, eight seeds each; details and intervals are in [measured results](docs/results.md).

- Under heavy stress the controller gets 3 to 4 points more devices to their quality target than fixed
  rules, but loses 1 to 2 points more data.
- On a quiet night it uses 21 % less power, for 0.05 points of quality.
- In ordinary random conditions no clear advantage over the fixed rules has been shown.
- The project's most original idea, simulating a further failure before a station may sleep, was not better
  than a fixed margin of spare capacity.

The [expected benchmarks](docs/expected_benchmarks.md) are targets for a later run, **not results**.

## Dashboard

![Live network page: signal map, stations and the panel of a failed station](docs/images/live_network.png)

```bash
make setup-node   # only if Node.js 22 or newer is not installed; stays inside the project
make serve        # then open http://127.0.0.1:8000
```

Run a preset or your own scenario, watch the network, steer single stations and inject faults. The
server only accepts connections from this computer. It keeps the last 20 runs in `runs/aether6.db`.
Interactive API documentation is at http://127.0.0.1:8000/docs, and the
[API reference](docs/api_reference.md) explains the live streams and settings.

## Results of a command-line run

Each run gets its own folder under `runs/`:

| File | Content |
|---|---|
| `summary.json` | Metrics, seed, configuration hash, code version, trajectory fingerprint |
| `config.yaml` | The full configuration; enough to repeat the run |
| `network`, `base_stations`, `devices` (`.csv` or `.parquet`) | Telemetry a monitoring system could observe |
| `ground_truth` | True health and failures, for labelling only; never a model input |
| `events.jsonl` | Failures, repairs, sleep and wake-ups |
| `incidents.jsonl`, `actions.jsonl` | What the controller noticed and did, with reasons |

A telemetry row stamped `t` covers the interval that ends at `t`.

## Documentation

- [Architecture](docs/architecture.md) and design decisions
- [Simulation models](docs/simulation_models.md): equations, parameters and sources
- [Self-healing](docs/self_healing.md): the controller and measured results
- [Prediction](docs/prediction.md): datasets, models and test results, including what did not work
- [Energy saving](docs/energy.md): when stations sleep, and what it costs
- [NVIDIA and compute integration](docs/nvidia_integration.md)
- [Unified controller](docs/unified_controller.md): how it decides, results against the fixed rules
- [Digital twin](docs/digital_twin.md): what it may know, how it checks itself, measured accuracy
- [Measured results](docs/results.md) and, separately, [expected benchmarks](docs/expected_benchmarks.md)
- [Reinforcement learning](docs/reinforcement_learning.md): a failed training, its cause, and the placeholder
- [Invention disclosure](docs/invention_disclosure.md): a working draft with open questions
- [Installation](docs/installation.md) and [contributing](CONTRIBUTING.md)
- [Protocol of the final benchmark](docs/experiment_protocol.md), which has not been run
- [API reference](docs/api_reference.md) and [roadmap](docs/development_roadmap.md)
- [Limitations](docs/limitations.md): read this before using any number
- [Research methodology](docs/research_methodology.md) and [novelty hypotheses](docs/novelty_hypotheses.md)

No licence has been chosen yet, so all rights are reserved for now.
