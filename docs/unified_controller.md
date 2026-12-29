# Unified controller

Tries its options in the digital twin before it touches the network, and checks afterwards whether
the network really improved. `--controller unified` heals only. `--controller aether6` also
[saves energy](energy.md). All results are simulated.

## How a decision is made

1. **Notice.** Incidents come from the same detector as in the [reactive baseline](self_healing.md).
   Two more reasons to think: a health reading that makes a failure likely, and a station above 85 %
   load. The failure probability is the share of failures observed at that reading in the training
   data, because [no learned model did better](prediction.md).
2. **Propose.** What the fixed rules would do, relays over up to three neighbours, handover biases of
   different size, more power around an outage, and waking a station. Impossible commands and
   settings still in their cooldown are dropped.
3. **Try.** Every option runs in the twin over the same 4 possible futures, for 20 s, plus the
   wake-up time if a station could be woken. If a failure is likely, everything is also tried with
   that failure, and the two results are weighted by its probability.
4. **Combine.** The best useful options of different stations are tried together as well.
5. **Rule out.** An option is dropped if critical devices would lose more than 0.5 points of service
   or if more than 0.25 additional stations would be overloaded on average.
6. **Weigh.** Utility = benefit + saved energy - cost - risk. All of it is in points: one point is
   1 % of all devices with their quality target met.
7. **Act** if the best option reaches 0.5 points. Going back to normal settings needs less.
8. **Verify.** After the same time the observed service level is compared with the level predicted for
   no action. If the network did clearly worse than that, the commands are undone and those settings
   are locked for 60 s. Actions that did not keep their promise count for less in later decisions.

| Risk | Meaning | Weight |
|---|---|---|
| Disruption | Service lost in the futures that get worse | 0.5 per point |
| Cascade | Stations newly overloaded | 2 per station |
| Coverage loss | Devices without a cell | 1 per point |
| Uncertainty | Disagreement between futures | 0.25 per point of standard deviation |
| Twin error | Recent error of the twin, relative to its limit | 0.5 |
| Reversal | Extra handovers | 0.02 per percent of devices |

The weights are engineering choices, set before the evaluation (`controllers/risk.py`).

**Limits.** At most 12 commands per minute, and 20 s before the same setting changes again.
**Fallback.** While the twin is out of step, or before its first check, the fixed rules decide.
**Person in the loop.** With "Act without asking" switched off, the controller only proposes. A
proposal stays open for 60 s. The newest decision can be undone at any time.

## Failures that spread

With `overload: {enabled: true}` a station that has been saturated for 60 s shuts down for 90 s, so
its neighbours inherit the load. The figures are assumptions. The twin does not know this rule. It
only sees overload coming.

`digital_twin/cascade.py` estimates in 5 ms who would inherit the load of each station and which
overloads could follow. Checked against the simulator on 9 development runs, it predicts the change
in load of the other stations with a mean error of 3.4, 6.9 and 7.6 % of a station's resources at
traffic scales 1, 1.5 and 2, against 4.1, 9.1 and 8.3 % for assuming no change. At scale 1.5 it found
4 of 8 real overloads, with 3 false alarms. That is good enough for an overview, so decisions use the
full twin simulation.

## Results

These are the results of Phase 6, when data loss did not count in the score. Newer figures are in
[energy saving](energy.md).

`--controller unified` against the reactive baseline on 8 paired seeds (1 to 8). The design was
fixed on seeds 101 to 103 before. In brackets: 95 % confidence interval of the paired difference.

| Scenario | Quality target met: none / reactive / unified | Unified vs reactive, points | Data lost vs reactive, points | Power vs reactive |
|---|---|---|---|---|
| 02 congestion | 94.07 / 93.50 / 93.70 % | +0.20 [-0.16, +0.56] | +0.35 [-0.17, +0.87] | -5 W |
| 03 equipment degradation | 99.94 / 99.89 / 99.97 % | +0.08 [-0.02, +0.17] | 0.00 | -5 W |
| 04 backhaul failure | 94.03 / 99.95 / 99.95 % | 0.00 | 0.00 | 0 W |
| 05 interference | 99.00 / 99.14 / 99.05 % | -0.09 [-0.21, +0.03] | +0.01 [-0.01, +0.02] | -4 W |
| 09 emergency | 84.55 / 84.76 / 85.22 % | +0.45 [-0.07, +0.98] | **+1.21 [+0.21, +2.21]** | 0 W |
| 10 combined stress | 71.03 / 74.70 / 77.30 % | **+2.60 [+0.70, +4.50]** | **+1.65 [+0.89, +2.42]** | -36 W |
| 11 sparse outage | 98.47 / 98.83 / 98.89 % | +0.06 [+0.00, +0.11] | -0.03 [-0.09, +0.04] | +5 W |
| 12 failure during sleep | 68.29 / 74.13 / 78.18 % | **+4.04 [+2.62, +5.47]** | **+4.01 [+2.95, +5.07]** | +3 W |
| 13 cascade | 90.54 / 91.66 / 92.23 % | +0.56 [-1.02, +2.14] | +0.64 [-0.33, +1.61] | +9 W |

What this shows:

- Under heavy stress the controller gets clearly more devices to their target than the fixed rules
  (scenarios 10 and 12). In simple cases it does the same as the rules.
- **It pays for that with lost data.** Its utility counts devices, not megabits, so it favours many
  modest devices over a few demanding ones. The specification lists packet loss in the objective.
  It was missing here and is added with the [energy optimisation](energy.md).
- Critical devices lose 0.11 points of service against the rules in scenario 12 [-0.19, -0.02]. The
  hard limit works on predictions, so small losses still get through.
- Overload shutdowns in scenario 13 fell from 3.4 per run without control and 2.4 with the rules to
  1.9. With 8 seeds none of these differences is significant, so preventing cascades is not proven.
- About 40 % of the verifications ended as inconclusive, because a new incident arose meanwhile. Of
  the others, 353 of 421 kept their promise and 7 were undone.

## Limits

- The twin shares the simulator's equations, which favours this controller over the rules. See
  [digital twin](digital_twin.md).
- A decision takes up to about two seconds of computing. The simulation waits for it, a real network
  would not.
- Verification compares with a prediction, because nobody can observe what would have happened
  without the action. An error of the twin can therefore pass as success or failure.
- The failure probabilities come from the simulated training data and depend on how often stations
  wear out there.
