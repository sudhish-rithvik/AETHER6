# Simulation models

System-level downlink model. Quantities in equations are linear (W, Hz, bit, s) unless marked dB.
Defaults are engineering choices, not 6G specifications.

## Propagation

`PL(d) = FSPL(1 m) + offset + 10 n log10(d) + X`, with `d` the 3D distance, at least 1 m.

| Cell | Path | Offset (dB) | n | Shadowing σ (dB) | Reproduces |
|---|---|---|---|---|---|
| Macro | LOS | -4.4 | 2.2 | 4.0 | UMa LOS PL1 |
| Macro | NLOS | 0 | 3.0 | 7.8 | UMa NLOS, optional formula |
| Small | LOS | 0 | 2.1 | 4.0 | UMi street canyon LOS PL1 |
| Small | NLOS | 0 | 3.19 | 8.2 | UMi NLOS, optional formula |

Source: 3GPP TR 38.901 v14.0.0, Table 7.4.1-1, read from the ETSI copy. The tests check agreement
within 0.1 dB. The table is valid for 0.5-100 GHz, so the 140 GHz profile extrapolates beyond it.

- **Line of sight** is geometric: a link is NLOS if its 2D segment crosses a building. Macro sites
  that fall on a building are treated as rooftop sites, which that building does not block.
- **Shadowing** is correlated along each device's path, `exp(-Δd / d_corr)`, with 50 m (macro) and
  13 m (small) from Table 7.5-6 (NLOS values). It is independent between sites.
- **Fast fading** is a gamma-distributed power gain with mean 1 and shape 8. It represents what is
  left after averaging over a wide band and a one-second tick; shape 1 gives Rayleigh fading. The
  value 8 is an assumption.

## Link rate

`SINR = S / (Σ activity_b P_b + external + N)`, `N = -174 dBm/Hz + noise figure`.

Interfering cells count in proportion to the power they radiated in the previous tick, so load in
one cell degrades its neighbours. All cells use the same frequencies.

`SE = (1 - 0.14) · min(0.6 log2(1 + SINR), 7.4)`, and 0 below -10 dB. The Shannon capacity is only
an upper bound; the attenuation and overhead are assumed typical values.

## Scheduling, queues and latency

- Resource blocks are shared max-min fairly among devices with data, after strict priority between
  service classes. The backhaul limit is then applied in the same way.
- Unserved data waits in a finite buffer per device; the excess is lost. If a cell disappears
  abruptly, the data waiting there is lost.
- `latency = processing + backhaul delay + S_radio/(1-ρ) + S_backhaul/(1-ρ) + backlog/rate`. The
  middle terms are the M/G/1 processor-sharing delay for one packet, with ρ capped at 0.99.
  Latency is undefined, not zero, for devices without service.

## Association

A device joins the strongest cell above -120 dBm RSRP and hands over when a neighbour is 3 dB
better. After an abrupt loss it needs 3 s to attach again; before planned sleep it is handed over.

## Energy

`P = P_static + α P_radiated + P_processing` while active.

| Cell | Static + processing (W) | α | Sleep (W) |
|---|---|---|---|
| Macro, 20 W | 100 + 30 | 4.7 | 75 |
| Small, 6.3 W | 43 + 13 | 2.6 | 39 |

Source: EARTH project deliverable D2.3, Table 8, for one transceiver chain. The split between static
and processing power is our assumption; their sum is the published value. These are figures for LTE
equipment of about 2010. Waking takes 30 s (macro) or 10 s (small) at idle power; both are assumed.

## Metrics

| Metric | Definition |
|---|---|
| Availability | Share of device-ticks with a cell, a usable link and a working backhaul |
| QoS satisfied | Share of device-ticks that also meet the class's minimum rate (or its demand, if lower) and maximum latency |
| Packet loss | Lost bits / (lost + delivered) |
| Energy efficiency | Delivered bits / consumed energy |

Summaries exclude the first 10 s.
