# Expected benchmarks

> **These are targets and expectations, not measurements.** No number in the columns "Target" and
> "Expected" was observed. Do not quote them as results. What was measured is in
> [measured results](results.md).

They say what the [final benchmark](experiment_protocol.md) should show if the project works as
intended, so that a later run can be judged against something written down before it.

## Main questions

Expected values assume that the small effects of the trial run are real. The ranges are what 100 seeds
would give at the spread seen there.

| | Compared with | Metric | Measured in the trial (8 seeds) | Expected with 100 seeds | Target |
|---|---|---|---|---|---|
| H1 | Fixed rules | Quality target met | +0.18 points [-0.49, +0.86] | +0.2 ± 0.2 points; about a 60 % chance to be significant | At least +0.25 points |
| H2 | 50 % margin | Quality target met | +0.27 points [-0.15, +0.69] | +0.3 ± 0.1 points | Above 0 |
| H2 | 50 % margin | Power | +4 W [-11, +19] | +4 ± 4 W | At most +1 % (11 W) |
| H3 | No control | Power | -40 W [-104, +24] | -40 ± 15 W | At least 3 % less (34 W) |
| H3 | No control | Critical devices served | -0.07 points [-0.18, +0.04] | -0.07 ± 0.03 points | Loss below 0.5 points |

The expectation is optimistic. It takes the trial at face value, and the trial used seeds that were also
used for tuning. On the published scenarios with other seeds, H2 showed no advantage.

## Single abilities

| Ability | Measured so far | Target |
|---|---|---|
| Power on a quiet night (scenario 14) | -21 % | -20 % or better, at no more than 0.1 points of quality |
| Quality under combined stress (scenario 10), to fixed rules | +3.4 points | +3 points |
| Quality after a failure during sleep (12), to fixed rules | +4.1 points | +4 points |
| Data lost in those two cases, to fixed rules | +1.3 and +1.9 points | No more than +0.5 points: **not met** |
| Overload shutdowns, to no control | 1.88 instead of 2.75 per run, not significant | 30 % fewer |
| Failure prediction, area under precision and recall | 0.34 for the health threshold | A learned model at 0.45: **not met** |
| Error of the load forecast 30 s ahead | 0.123 against 0.135 for the last value | 15 % below the last value: **not met** (9 %) |
| Simulation speed, default network | 693 times real time | At least real time |

## Reinforcement learning

No numbers are expected, because nothing measured supports any. The bar for making a learned policy a
default is fixed instead: on seeds never used before, at least the quality of the fixed rules at no more
power, with three training seeds.

| | Quality to fixed rules | Power to fixed rules |
|---|---|---|
| Bar | No worse | No higher |
| Best policy of the failed first training | +0.25 points [-0.02, +0.52] | **+194 W** [+130, +258] |
| `placeholder` | Not a model: it does nothing, so its results are those of no control | |
