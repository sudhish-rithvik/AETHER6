# Development roadmap

| Phase | Deliverable | Status |
|---|---|---|
| 0 | Project setup, documentation, research plan | Done, except the licence choice |
| 1 | Command-line network simulator | Done |
| 2 | API, database and dashboard | Done |
| 3 | Reactive self-healing baseline | Done: [results](self_healing.md) |
| 4 | Datasets, failure and congestion prediction, anomaly detection | Done: [results](prediction.md) |
| 5 | Digital twin | Done: [results](digital_twin.md) |
| 6 | Risk-aware unified controller | Done: [results](unified_controller.md) |
| 7 | Energy optimisation | Done: [results](energy.md) |
| 8 | Optional NVIDIA integrations | Done: [what works](nvidia_integration.md) |
| 9 | Reinforcement learning | **Partly done.** Environment, algorithms and tests work. First training [failed](reinforcement_learning.md), second stopped; an untrained placeholder stands in |
| 10 | Benchmarks, statistics and manuscript material | **Partly done.** Experiment engine, statistics, reports, protocol, [trial results](results.md) and [invention draft](invention_disclosure.md) exist. Final benchmark not run, manuscript not written |

Work stopped on 2026-12-30, at the owner's request, to move on to another project.

## Picking it up again

In this order:

1. **Set up:** `make setup`, then `make models` for the prediction models.
2. **Train the learned policies**, about an hour for each training seed. See
   [training it later](reinforcement_learning.md#training-it-later). Optional: without them, the placeholder
   stays.
3. **Run the final benchmark** from a clean commit, an estimated four hours in total. It continues where it
   stopped if the command is repeated:

   ```bash
   uv run --no-sync aether6 experiment configs/experiments/final_random.yaml
   uv run --no-sync aether6 experiment configs/experiments/final_scenarios.yaml
   uv run --no-sync aether6 experiment configs/experiments/final_ablation.yaml
   uv run --no-sync aether6 ray-trace --config configs/default.yaml --name city \
     --set topology.buildings.layout=manhattan --set topology.buildings.count=8
   uv run --no-sync aether6 experiment configs/experiments/final_mismatch.yaml
   ```

   Change nothing in the controllers between the plans. Seeds from 201 up have never been used; once they
   have been looked at, they cannot serve for tuning.
4. **Judge** the results by the rules in the [protocol](experiment_protocol.md), and compare them with the
   [expected benchmarks](expected_benchmarks.md).
5. **Then write the paper.** Read the closest works in full first, and repeat the search
   ([novelty hypotheses](novelty_hypotheses.md)).

## Open

- Prediction models were trained with one seed; the spread between seeds is unknown.
- The most original idea has no measured advantage yet.
- Patents were only looked at briefly. The method has been public since 2026-12-29.
- No licence has been chosen.
- Settings and a separate analytics page from the specification were not built. Experiments has its own
  page; settings are in [`.env.example`](../.env.example) and the YAML files.

## Benchmark

MacBook with Apple M5 and 16 GB, macOS 27.3.1, Python 3.12.10, one process, nothing saved to disk
(`make benchmark`, 2026-12-29):

| Case | Time per tick | Speed | Peak memory |
|---|---|---|---|
| 7 sites, 150 devices (default) | 1.44 ms | 693x real time | 77 MB |
| 19 sites, 600 devices | 10.88 ms | 92x real time | 155 MB |
| 37 sites, 1500 devices | 47.64 ms | 21x real time | 192 MB |

The targets of real-time speed and less than 2 GB are met for the default scenario.
