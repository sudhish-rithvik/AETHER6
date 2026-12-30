# Protocol of the final benchmark

**Status: not run.** The project was wrapped up on 2026-12-30 before the final runs. The plans are ready;
[expected benchmarks](expected_benchmarks.md) has the targets and [measured results](results.md) what
exists so far.

Written before the final runs (2026-12-29). Changes are listed at the end, with their date.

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
| `final_random.yaml` | Random faults and demand, with and without overload shutdowns | All baselines, Aether6, two margins, DQN and PPO once they are trained | 201 to 300 |
| `final_scenarios.yaml` | 13 published scenarios | Baselines A to E, Aether6, 50 % margin | 201 to 210 |
| `final_ablation.yaml` | As the first | Aether6 with one part taken out | 201 to 240 |
| `final_mismatch.yaml` | The network follows a ray-traced map, the twin a formula | A, B, D, Aether6, 50 % margin | 201 to 220 |

Baselines: A no control, B fixed rules, C the same rules acting on early signs of wear, D energy saving
by load alone, E the twin without uncertainty.

## Rules

1. Nothing was tuned on seeds above 200. Tuning used 101 to 116, earlier reports 1 to 8, prediction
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
uv run --no-sync aether6 experiment configs/experiments/final_random.yaml
```

For the learned policies, [train them](reinforcement_learning.md#training-it-later) first and replace
`placeholder` in `final_random.yaml` with `dqn, ppo`. In the trial a run took about 4 s with eight at a time,
so `final_random` (2000 runs with the placeholder) should take two to three hours and the others less than
two hours together. This is an estimate.

Each plan writes `reports/<name>/` with `plan.json`, one line per run in `runs.jsonl`, tables, figures
and `report.md`. An interrupted experiment continues when the command is repeated.

## Changes

**2026-12-30, before the first final run.** The trial run (seeds 101 to 108) gave the spread of the
paired differences. The smallest true difference on `random` that a test at the 5 % level finds in 80 %
of cases, without Holm's correction, which asks for more:

| Difference of Aether6 | Spread between seeds | 40 seeds | 100 seeds | Seen in the trial |
|---|---|---|---|---|
| Quality, to the fixed rules (H1) | 0.81 points | 0.36 | 0.23 | +0.18 |
| Quality, to the 50 % margin (H2) | 0.50 points | 0.22 | 0.14 | +0.27 |
| Power, to the 50 % margin (H2) | 18 W | 8 W | 5 W | +4 W |
| Power, to no control (H3) | 77 W | 34 W | 22 W | -40 W |

- `final_random` therefore uses 100 seeds instead of 40. The hypotheses and decision rules are unchanged.
  A true effect on H1 as small as in the trial would still be missed about 40 % of the time.
- The first training of the learned policies [failed](reinforcement_learning.md) and the second was
  stopped. `final_random` therefore names the untrained `placeholder` instead of DQN and PPO. When policies
  are trained, one per algorithm is to be chosen on seeds 101 to 116.
