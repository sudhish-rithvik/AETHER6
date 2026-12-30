# Energy saving

The controller `aether6` is the [unified controller](unified_controller.md) plus energy saving. While
the network is calm it tries, every 30 s in the digital twin, to put one of the three least loaded
stations to sleep or to lower its power by 3 dB. If nothing can be saved it asks less often, down to
every 120 s.

## When a station may sleep

These are hard limits on what the twin predicts, not weights. An option that breaks one is dropped,
however much it would save.

| Limit | Default |
|---|---|
| Load of the busiest station | at most 70 % |
| Critical devices served | no loss |
| Devices served | at most 0.2 points less |
| Devices with their quality target met | at most 0.5 points less |
| Extra damage if one of the two busiest other stations failed | at most 3 points |

The last limit is the idea under test: the twin lets another station fail and compares the damage
with and without the sleeping station. The usual alternative keeps a **fixed margin** of spare
capacity. Both are implemented (`reserve: failure` and `reserve: margin`) and differ in nothing else.

Sleeping stations are called back early: if load is heading for 70 % within 30 s, if a station fails,
or if one shows wear.

## The objective

Among allowed options the score decides, in points (1 point: 1 % of all devices). It contains the terms
of the specification: energy (0.01 per W), latency (0.2 per 100 ms), data loss (1 per point), service
quality and outage (1, and 2 for critical devices), switching (0.1 per command) and predicted failure
risk. All weights are settings (`Weights`, `EnergySettings`).

The weight of data loss was chosen on seeds 101 to 104 from 0, 0.5, 1 and 2.

## Results

Seeds 1 to 8, paired. The design was fixed on seeds 101 to 104 before. Baseline D (`energy`) sleeps by
load alone. In brackets: 95 % confidence interval of the paired difference.

| Scenario | Controller | Quality target met | Critical devices served | Data lost | Power |
|---|---|---|---|---|---|
| 14 quiet night | none | 99.99 % | 99.97 % | 0.00 % | 968 W |
| | energy only | 97.67 % | 98.70 % | 0.96 % | 661 W |
| | 50 % margin | 99.76 % | 99.71 % | 0.00 % | 729 W |
| | **aether6** | 99.94 % | 99.83 % | 0.00 % | 768 W |
| 15 waking city | none | 95.89 % | 99.97 % | 0.96 % | 1126 W |
| | energy only | 89.57 % | 99.49 % | 4.02 % | 923 W |
| | 50 % margin | 95.25 % | 99.81 % | 1.32 % | 1017 W |
| | **aether6** | 95.20 % | 99.86 % | 1.37 % | 1023 W |
| 16 failure at night | none | 99.82 % | 99.78 % | 0.00 % | 995 W |
| | energy only | 98.84 % | 99.10 % | 0.23 % | 810 W |
| | 50 % margin | 99.76 % | 99.62 % | 0.00 % | 892 W |
| | **aether6** | 99.74 % | 99.66 % | 0.00 % | 901 W |

- **Saving works.** Against no control, `aether6` uses 200 W (21 %) less on a quiet night
  [194, 206], 104 W (9 %) less in the waking city [85, 122] and 93 W (9 %) less in the night with
  failures [74, 113].
- **It is not free.** Quality falls by 0.05, 0.70 and 0.08 points, and critical devices served by 0.14,
  0.11 and 0.13 points. All six are statistically clear. The limits hold in the prediction, so small
  losses still occur.
- **Sleeping by load alone is much worse.** It saves about 100 W more but costs 2.3, 5.6 and 0.9 points
  of quality compared with `aether6`.
- **Simulating failures was not better than a fixed margin.** Quality differs from the 50 % margin by
  +0.18 [-0.01, +0.37], -0.06 [-0.36, +0.24] and -0.02 [-0.10, +0.06] points, and power is higher by
  39, 6 and 10 W. On the tuning seeds it had looked better. The [hypothesis](novelty_hypotheses.md)
  that this check pays off is **not supported so far**. A [trial](results.md) under random
  faults did not settle it, and the final benchmark that should has not been run.

With data loss in the score, the controller now loses less data than in
[Phase 6](unified_controller.md): in scenario 12 it is 1.91 points above the fixed rules
[+1.09, +2.73] instead of 4.01, and in scenario 10 it is 1.32 above [+0.47, +2.17] instead of 1.65. The
gain in quality remained: +4.11 [+3.20, +5.03] and +3.39 [+1.88, +4.91] points. It still trades data for
devices.

## Limits

- The wake-up times (30 s for large and 10 s for small stations) are assumptions. For the power model
  see [simulation models](simulation_models.md).
- Traffic grows within minutes here. A real day is slower, which would make waking up easier.
- The trend is a straight line through the last 30 s. Learned load forecasts exist
  ([prediction](prediction.md)) but are not used by the controller.
