# Limitations

- **The final benchmark has not been run.** [Results](results.md) rest on 8 seeds per scenario.
- **There is no trained learned policy.** `placeholder` does nothing.
- [Expected benchmarks](expected_benchmarks.md) are targets, not results.

Everything here is simulated and nothing has been calibrated against a real network. Relative
comparisons under identical conditions are the intended use; absolute values are not predictions.

## Radio
- Downlink only.
- Omnidirectional cells: no sectors, beamforming or MIMO layers. The higher-frequency profiles
  replace beamforming with a constant gain that also strengthens interference.
- Buildings block in 2D whatever their height. Devices can walk through them, with no added
  penetration loss beyond NLOS conditions.
- No breakpoint in the LOS path loss, no rain or molecular absorption, and no shadowing correlation
  between sites.
- The 140 GHz profile is exploratory and outside the validity range of the path loss model.

## Network
- A tick is one second. Behaviour below that (slots, HARQ, handover signalling) is averaged.
- Latency is an analytical estimate, not a per-packet measurement, and stays nearly flat until a
  cell approaches saturation.
- Handover has no failure model, and no admission control limits the devices per cell.
- Each site has one backhaul link to the core. A controller can
  relay it over one neighbour with a fixed reservation; the radio resources of that relay link are
  not modelled.
- Overload makes stations shut down only if `overload.enabled` is set (scenario 13). The rule, 60 s above
  98 % load, is invented to create cascades, not taken from real equipment.

## Failures and energy
- The numbered scenarios use wear in a straight line that the sensors see fully, which is easy to
  predict. The training data for [prediction](prediction.md) has curved, partly hidden and harmless
  wear as well, but these patterns are invented, not taken from real equipment.
- The power figures are for LTE-era equipment and are reused at every frequency.

## Observed behaviour that affects later research
- With the default dense layout and moderate load, losing one site does little harm, because
  neighbours cover its area. Self-healing can only show a benefit at higher load or with sparser
  sites, so benchmark scenarios must include those cases and report the easy ones too.

## Reproducibility
- The same configuration and seed gave bit-identical runs on the development machine. Other
  platforms or NumPy versions may differ in the last digits, which changes the fingerprint.
