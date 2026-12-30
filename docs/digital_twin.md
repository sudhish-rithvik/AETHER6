# Digital twin

A second simulation that follows the network through its telemetry, checks its own accuracy and tries
out actions before anyone carries them out. All results here are simulated.

## In short
- The twin foresees the effect of an action on satisfied devices with a mean error of 1.7 points; the
  true effects average 4.2 points. Correlation 0.89, over 1064 actions.
- Choosing by the twin ends 0.7 points short of the best of the tested options. Doing nothing ends
  6.2 points short.
- Its uncertainty ranges contain the truth 75 % of the time; 78 % would be ideal.
- **It shares the simulator's equations, which flatters it.** With wrong assumptions it gets worse but
  stays useful. It does not notice every kind of error.

## What the twin may know

It receives the same `Observation` as a controller and nothing else.

| Known | Estimated from telemetry | Out of reach |
|---|---|---|
| Sites, power limits, building map, radio parameters, subscriptions, commands given | Demand per cell, health and its trend, real capacity per station, shadowing, interference from outside, where devices are heading | Scheduled faults, true health, traffic settings, random numbers |

A test runs two networks that differ only in a failure five seconds ahead: both twins predict exactly
the same.

## Following the network (`state_manager`)
- States, power, handover bias, relays, positions, queues and serving cells are copied.
- **Shadowing.** The serving link is measured. What is known about the others fades with distance
  travelled. They are drawn from their normal distribution, cut off where the device would already
  have changed cells. Clipping to that limit instead overstated interference and load.
- **Demand** is offered traffic divided by the subscribed rate of the sending devices, per cell.
- **Capacity** compares traffic carried at the measured SINR with the resources reported as busy. It
  reveals wear that the health sensors miss, and also corrects a wrong link model.
- **Interference** is raised for devices whose SINR stays more than 3 dB below what the known cells
  explain.

## Trying out actions (`counterfactual`)

Each option runs in the same 8 possible futures, which differ in unknown shadowing, headings, traffic
and fading. Every difference between two options in one future therefore comes from the actions. An
evaluation can also assume that a given station fails after some seconds.

## Checking itself (`synchronization`)

Every 10 s the twin forecasts the next 10 s, and later compares. The error is the mean of three parts
between 0 and 1: station load, throughput and satisfied devices. If the mean of the last three checks
exceeds 0.1, the twin is **degraded** until it falls below 0.07. While degraded, recent samples count
for more, and confidence is below 0.5. Confidence is a scale for decisions, not a probability. A
command given in the meantime cancels the check, since the forecast then has no counterpart.

## Test

`uv run aether6 twin-accuracy` (about 11 minutes): eight seeds not used during development, 300 s
each. Every 40 s it tries five to seven options, good and bad ideas alike, over 30 s. The true effect
comes from two exact copies of the simulation, one with the action and one without. Only the test
sees these copies.

| Case | Error (points) | Correlation | Truth inside range | Choice by twin | Doing nothing |
|---|---|---|---|---|---|
| **All with correct beliefs** | 1.73 | 0.89 | 75 % | 0.67 | 6.18 |
| Busy network | 2.90 | 0.85 | 74 % | 1.70 | 5.59 |
| Backhaul failure | 0.48 | 0.98 | 74 % | 0.00 | 9.34 |
| Combined stress | 2.09 | 0.84 | 82 % | 0.86 | 5.92 |
| Sparse outage | 0.64 | 0.76 | 69 % | 0.10 | 3.34 |
| Failure during sleep | 2.46 | 0.85 | 75 % | 0.70 | 6.69 |

The last two columns are the distance from the best option in a simple score: points of satisfied
devices minus power, with 10 W worth one point. The score serves this test only. Much of the loss
from doing nothing is unsaved power.

The next cases are the busy network with something the twin does not know:

| Case | Error | Truth inside range | Choice by twin | Checks above the limit |
|---|---|---|---|---|
| Nothing wrong | 2.90 | 74 % | 1.70 | 4 % |
| Two stations with wear that no sensor shows | 2.46 | 79 % | 1.36 | 7 % |
| Obstacles weaker than believed | 2.88 | 75 % | 1.75 | 4 % |
| Obstacles stronger than believed | 3.11 | 69 % | 1.57 | 35 % |
| Links one third slower than believed | 3.21 | 66 % | 1.75 | 27 % |
| Links one third faster than believed | 3.39 | 62 % | 1.66 | 38 % |

Load forecasts 10 s ahead: mean error 5.2 % of a station's resources, against 6.7 % for assuming that
nothing changes.

## Limits
- With wrong link speeds the ranges become too narrow (62 to 66 %). They cover chance, not errors in
  the model itself.
- Weaker obstacles than believed go unnoticed. In this test they did little harm.
- Capacity recalibration was added after a development run in which hidden wear had made the choices
  clearly worse without raising the sync error.
- The cost of shifting devices to other cells is underestimated: 0.8 points predicted, 1.3 true.
- Positions, counters and SINR arrive without error or delay. Real ones would not.
- The twin holds the present constant: it expects neither new faults nor surges. A failure can only
  be assumed explicitly.
- One evaluation of two options over 30 s takes about one second for the default network.

## Should the horizon adapt to the situation?

**No benefit was found; the horizon stays fixed at 20 s.** `aether6 horizon` lets the twin choose among
the same options with five horizons, at 400 moments in the published scenarios (seeds 101 to 108). What
each choice was worth comes from copies of the network with its exact future. The number is the share of
satisfied devices, in points, that the choice loses against the best option.

| Judged over | 5 s | 10 s | 20 s | 40 s | 80 s | Best horizon known for each decision |
|---|---|---|---|---|---|---|
| 20 s | 0.96 | 0.98 | **0.82** | 0.85 | 1.12 | 0.51 |
| 60 s | 1.04 | 0.97 | **0.81** | 0.85 | 0.96 | 0.44 |

The last column shows that horizons do matter for single decisions, but it uses knowledge nobody has
beforehand. Four signs that a controller could see were tried: a busy network, changing demand, a worn
station, an inaccurate twin. The horizon was chosen per situation on half of the seeds and measured on
the other half. Nothing improved: either 20 s was best in both situations, or the change was +0.04
points of loss [-0.08, +0.16].

This does not rule out other signs. "Changing demand" was true in 97 % of the decisions and "worn
station" in 6 %, so these two were hardly tested.
