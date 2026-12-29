# Protocol of the final benchmark

Written before the final runs (2026-12-29). Changes after the first final run are listed at the end.

## Questions and decision rules

| | Hypothesis | Tested on | Supported if |
|---|---|---|---|
| H1 | Aether6 keeps more devices at their quality target than the fixed rules (baseline B) | `random` | The difference in *quality target met* is positive, p < 0.05 |
| H2 | Checking what a further failure would do beats a fixed margin of spare capacity (`margin-50`) | `random` | Power is lower and quality not worse by more than 0.5 points, or quality is higher and power not higher by more than 1 % |
| H3 | Aether6 uses less power than no control without serving fewer critical devices | `random` | Power is lower, p < 0.05, and the lower end of the interval for *critical devices served* is above -0.5 points |

H2 is the test of the most original idea of this project, so its refutation is as much a result as its
confirmation. "Not worse by more than" refers to the end of the 95 % confidence interval, not to
the mean. Everything else is exploratory.

## Experiments

| Plan in `configs/experiments/` | Cases | Controllers | Seeds |
|---|---|---|---|
| `final_random.yaml` | Random faults and demand, with and without overload shutdowns | All baselines, Aether6, two margins, DQN and PPO | 201 to 240 |
| `final_scenarios.yaml` | 13 published scenarios | Baselines A to E, Aether6, 50 % margin | 201 to 210 |
| `final_ablation.yaml` | As the first | Aether6 with one part taken out | 201 to 240 |
| `final_mismatch.yaml` | The network follows a ray-traced map, the twin a formula | A, B, D, Aether6, 50 % margin | 201 to 220 |

Baselines: A no control, B fixed rules, C the same rules acting on early signs of wear, D energy saving
by load alone, E the twin without uncertainty.

## Rules

1. Nothing was tuned on seeds above 200. Tuning used 101 to 108, earlier reports 1 to 8, prediction
   models 1000 and up, and learned policies 100 000 and up.
2. All controllers meet the same traffic, movement, fading and faults on a seed. The unit of analysis
   is the seed: differences are formed per seed.
3. Tables give mean, standard deviation, the paired difference and its 95 % interval (Student's t).
   Within one metric, p-values are adjusted over all cases and opponents of the plan (Holm).
4. All runs count. A crash is fixed and the whole plan is repeated with the new code.
5. The runs use a clean commit. Its hash and the fingerprints of policies and maps are in every
   `plan.json`. Tracing the same map twice changed 0.4 % of its cells by more than 1 dB.
6. Computing times are measured while other runs use the same computer and are only a rough guide.

## Repeating it

```bash
uv sync --all-extras
uv run aether6 train-rl --config configs/default.yaml --duration 500 --algorithm ppo   # and dqn
uv run aether6 experiment configs/experiments/final_random.yaml
```

Each plan writes `reports/<name>/` with `plan.json`, one line per run in `runs.jsonl`, tables, figures
and `report.md`. An interrupted experiment continues when the command is repeated.

## Changes

None so far.
