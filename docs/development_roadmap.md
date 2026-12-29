# Development roadmap

| Phase | Deliverable | Status |
|---|---|---|
| 0 | Project setup, documentation, research plan | Done, except the licence choice |
| 1 | Command-line network simulator | Done |
| 2 | API, database and dashboard | Next. **Needs Node.js, which is not installed** |
| 3 | Reactive self-healing baseline | |
| 4 | Datasets, failure and congestion prediction, anomaly detection | |
| 5 | Digital twin | Isolated cloning is ready |
| 6 | Risk-aware unified controller | |
| 7 | Energy optimisation | Sleep, wake-up and the power model are ready |
| 8 | Optional NVIDIA integrations | |
| 9 | Reinforcement learning | |
| 10 | Benchmarks, statistics and manuscript material | |

## Carried forward from Phase 1
- Phase 3: backhaul rerouting; sparser and more heavily loaded scenarios in which healing matters.
- Phase 4: varied and partly hidden degradation patterns (see [limitations](limitations.md)).
- Phase 5: mismatch between twin and simulator (the rest of specification scenario 8).
- Phase 6: overload-induced failures, for real cascades.

## Benchmark

MacBook with Apple M5 and 16 GB, macOS 27.3.1, Python 3.12.10, one process, nothing saved to disk
(`make benchmark`, 2026-12-29):

| Case | Time per tick | Speed | Peak memory |
|---|---|---|---|
| 7 sites, 150 devices (default) | 1.44 ms | 693x real time | 77 MB |
| 19 sites, 600 devices | 10.88 ms | 92x real time | 155 MB |
| 37 sites, 1500 devices | 47.64 ms | 21x real time | 192 MB |

The targets of real-time speed and less than 2 GB are met for the default scenario.
