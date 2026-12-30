# Measured results

Everything on this page was measured, in simulation. Target values are kept apart, in
[expected benchmarks](expected_benchmarks.md).

**The [final benchmark](experiment_protocol.md) with 100 random scenarios has not been run.** What
exists are eight seeds per published scenario and a trial run. Treat both as preliminary.

## In short

| Question | Answer so far | Where |
|---|---|---|
| Does Aether6 help under heavy stress? | Yes. In scenarios 10 and 12, 3.4 and 4.1 points more devices meet their quality target than with fixed rules, at 1.3 and 1.9 points more lost data | [Energy saving](energy.md) |
| Does it help in ordinary random conditions? | Not shown. +0.18 points against the fixed rules [-0.49, +0.86] | Below |
| Does it save energy? | Yes when demand is low: 21 % on a quiet night, for 0.05 points of quality. Under random conditions -40 W [-104, +24], not clear | [Energy saving](energy.md), below |
| Is simulating a further failure better than a fixed margin? | **Not shown.** This is the project's most original idea | [Energy saving](energy.md), below |
| Do learned models predict failures better than a threshold on the health sensor? | No | [Prediction](prediction.md) |
| Do the predictions hold up once a controller acts? | Load forecasts get worse, by 23 % at 30 s | [Prediction](prediction.md#with-a-controller-in-the-loop) |
| Does adapting the look-ahead help? | No benefit found | [Digital twin](digital_twin.md) |
| Does reinforcement learning help? | The first training failed; the corrected one was stopped early | [Reinforcement learning](reinforcement_learning.md) |
| Does the twin choose good actions? | Yes. Its choices lose 0.67 points against the best option; doing nothing loses 6.18 | [Digital twin](digital_twin.md) |

## Trial benchmark

Run on 2026-12-30 to plan the final one: random faults and demand, seeds 101 to 108, 96 runs. In the
second case, overloaded stations also shut down. **Seeds 101 to 108 were used for tuning as well, which
may flatter Aether6.**

Means over seeds. In brackets: 95 % confidence interval of Aether6 minus that controller.

| Random faults | Quality target met | Critical devices served | Data lost | Power |
|---|---|---|---|---|
| **Aether6** | 94.11 % | 99.86 % | 3.01 % | 1087 W |
| A: no control | 93.70 % [-0.35, +1.17] | 99.93 % [-0.18, +0.04] | 2.97 % [-0.43, +0.51] | 1127 W [-104, +24] |
| B: fixed rules | 93.93 % [-0.49, +0.86] | 99.94 % [-0.19, +0.02] | 2.71 % [-0.17, +0.77] | 1134 W [-107, +14] |
| D: energy only | 91.41 % [+1.01, +4.40] | 99.28 % [-0.30, +1.46] | 3.75 % [-1.76, +0.29] | 1011 W [+26, +127] |
| 50 % margin | 93.84 % [-0.15, +0.69] | 99.86 % [-0.08, +0.09] | 2.98 % [-0.03, +0.08] | 1083 W [-11, +19] |

| With overload shutdowns | Quality target met | Critical devices served | Data lost | Power | Shutdowns per run |
|---|---|---|---|---|---|
| **Aether6** | 93.09 % | 99.52 % | 3.64 % | 1062 W | 1.88 |
| A: no control | 91.84 % [-0.45, +2.95] | 99.50 % [-0.22, +0.26] | 4.21 % [-1.84, +0.70] | 1085 W [-101, +56] | 2.75 [-2.17, +0.42] |
| B: fixed rules | 92.34 % [-1.12, +2.61] | 99.56 % [-0.20, +0.12] | 3.94 % [-1.79, +1.19] | 1099 W [-104, +32] | 2.50 [-1.71, +0.46] |
| D: energy only | 89.79 % [+1.21, +5.38] | 98.65 % [-0.09, +1.82] | 4.69 % [-2.33, +0.23] | 968 W [+46, +142] | 2.62 [-1.82, +0.32] |
| 50 % margin | 92.81 % [-0.14, +0.70] | 99.52 % [-0.08, +0.09] | 3.62 % [-0.04, +0.08] | 1059 W [-11, +19] | 1.88 [0, 0] |

![Aether6 minus each other controller, with confidence intervals](images/trial_benchmark.png)

After correction for the number of comparisons, few differences remain, and none favours Aether6. It is
less energy-efficient than sleeping by load alone (in the second case it also uses clearly more power), it
gives more commands than no control, and it takes longer to decide. **Nothing here shows that Aether6 beats the fixed rules in ordinary
conditions.** Eight seeds are too few for differences this small, which is why the final plan has 100.

All metrics and controllers are in [`data/trial_benchmark.csv`](data/trial_benchmark.csv).
To repeat it, take `configs/experiments/final_random.yaml`, set `first_seed: 101` and `seeds: 8`, and use
the controllers `none, reactive, energy, aether6, margin-50, no-loss`.
