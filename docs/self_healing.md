# Self-healing

## Reactive controller (baseline B)

`uv run aether6 run --config configs/scenarios/04_backhaul_failure.yaml --controller reactive`

After every telemetry sample the controller updates its incidents, derives the desired setting of
each station from the open ones, and issues a command only where that setting changes. Closing an
incident therefore undoes its actions. It sees telemetry only, never the ground truth.

| Incident | Opens | Closes | Response |
|---|---|---|---|
| Outage | No reports for 2 s | Reports for 2 s | Wake the nearest sleeping neighbour. Raise the power of 3 neighbours, only if more than 1 % of devices stay without a cell for 5 s |
| Backhaul fault | Link at 20 % of nominal or less for 2 s | 80 % or more for 5 s | Send the traffic over a neighbour's backhaul; without a relay link, move devices away |
| Equipment fault | Health sensor at 40 % or less for 5 s | 80 % or more for 5 s, or outage | Move devices away before the station fails |
| Congestion | Radio load of 90 % or more for 5 s | 60 % or less for 15 s | Wake a sleeping neighbour; shift edge devices in steps of 2 dB, up to 4 dB |

The thresholds are engineering choices, not values from a standard.

**Relay.** A relayed station reserves the smaller of its relay link (300 Mbit/s macro, 150 Mbit/s
small; our assumption) and half of what the neighbour's backhaul has left. The neighbour loses the
same amount. Only one hop is allowed.

**Moving devices away** uses a handover bias of -24 dB, the 3GPP limit. Devices right next to the
station can stay on it.

## Results

Mean of 8 paired seeds (1 to 8), with the 95 % confidence interval of the paired difference. All
values are simulated. Repeat one row with
`uv run aether6 compare --config configs/scenarios/<name>.yaml --seed 1 --seeds 8`.

| Scenario | Devices meeting their quality target, none → reactive | Data lost, none → reactive | Extra power |
|---|---|---|---|
| 01 base station failure | 99.90 → 99.90 % (no action taken) | 0 → 0 % | 0 W |
| 02 traffic congestion | 94.07 → 93.50 % **[-0.80, -0.34]** | 13.83 → 13.14 % [-0.94, -0.43] | +12 W |
| 03 equipment degradation | 99.94 → 99.89 % [-0.13, +0.04] | 0 → 0 % | +7 W |
| 04 backhaul failure | 94.03 → 99.95 % **[+5.11, +6.71]** | 3.49 → 0.00 % [-4.63, -2.35] | +6 W |
| 05 interference | 99.00 → 99.14 % [-0.03, +0.31] | 0.14 → 0.12 % [-0.04, +0.01] | +5 W |
| 06 low demand | 99.98 → 99.98 % (no action taken) | 0 → 0 % | 0 W |
| 07 multiple failures | 77.94 → 77.69 % [-0.97, +0.46] | 3.28 → 3.21 % [-0.18, +0.06] | +8 W |
| 08 noisy sensors | 99.94 → 99.90 % [-0.13, +0.05] | 0 → 0 % | +7 W |
| 09 emergency | 84.55 → 84.76 % [-0.59, +1.01] | 1.84 → 1.92 % [-0.20, +0.35] | +9 W |
| 10 combined stress | 71.03 → 74.70 % **[+2.43, +4.90]** | 22.52 → 20.75 % [-2.58, -0.95] | +56 W |
| 11 sparse outage | 98.47 → 98.83 % **[+0.21, +0.52]** | 0.23 → 0.12 % [-0.34, +0.12] | +42 W |
| 12 failure during sleep | 68.29 → 74.13 % **[+3.11, +8.58]** | 15.74 → 10.23 % [-7.48, -3.53] | +175 W |

What this shows:

- Relaying backhaul and waking sleeping cells help clearly.
- After a plain outage in a dense network, there is nothing to heal: devices reselect cells by
  themselves and the neighbours have room.
- Load shifting is a trade. In scenario 02 it loses less data, but fewer devices meet their target,
  because moved devices get a weaker signal and more interference.
- So a reasonable-looking recovery action can do harm. This is the effect that hypothesis 16.3 is
  about, and the later controllers have to beat this baseline, not the empty one.

Two responses were changed after measuring them on separate seeds (101 to 106): the load shift was
limited to 4 dB instead of 8 dB, and extra power is used only for coverage holes. Seeds 1 and 2 had
also been looked at in a first trial, before those changes. With 12 scenarios and several metrics,
single intervals that barely exclude zero should not be over-read.

## Recovery metrics

`compare --out file.json` stores, for every disruption: the time until an incident was opened, the
time until service quality was back within 2 percentage points of the 30 s before the fault for at
least 10 s, and the quality lost until the repair. "Recovered" can be true because devices helped
themselves; the paired comparison shows what the controller added.
