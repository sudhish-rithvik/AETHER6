# NVIDIA and compute integration

Everything here is optional. The simulator, controllers and tests run without any of it, and nothing
needs an NVIDIA GPU.

| Item | State |
|---|---|
| Path loss maps from Sionna RT | **Works.** Tested with Sionna RT 2.2.1 on one Apple Silicon Mac |
| City as an OpenUSD file for Omniverse | **Works.** File checked with Pixar's `usd-core`; not opened in Omniverse |
| Training on Apple or NVIDIA GPUs | `train --device`. **MPS works** (small test: same accuracy as the CPU, 5 s instead of 12 s). CUDA was not run here |
| Sionna PHY and SYS | Not used |
| AI Aerial, Aerial Omniverse Digital Twin | **Not integrated.** Both need NVIDIA infrastructure that was not available |
| Remote computing | Only a name in the interface; selecting it is an error |

## Ray-traced path loss

```bash
uv sync --extra sionna
uv run aether6 ray-trace --config configs/default.yaml --name city \
  --set topology.buildings.layout=manhattan --set topology.buildings.count=8
uv run aether6 run --config configs/default.yaml --set radio.loss_map=city \
  --set topology.buildings.layout=manhattan --set topology.buildings.count=8
```

The adapter (`backend/integrations/sionna_rt.py`) builds a 3D scene from the simulated layout:
buildings are concrete boxes of 20 m on flat ground. It traces reflections and diffraction, without
diffuse scattering or transmission through walls, and stores the loss on a 10 m grid in
`maps/<name>.npz`. The simulator interpolates in it in place of its formula and random shadowing. A map is
refused for another layout or frequency.

Sionna picks CUDA, then Apple's Metal, then the CPU (which needs LLVM). Its documentation does not
mention Macs. In free space the traced gain equalled the formula to within 0.001 dB on the Mac's GPU.

Comparison with the simulator's own formula, for 25 random buildings and 7 sites at 3.5 GHz:

| Links | Cells reached | Median difference, traced minus formula | Spread (std) |
|---|---|---|---|
| Line of sight | 100 % | -2.1 dB | 1.4 dB |
| Behind buildings | 99.8 % | **-12 dB** | 10.8 dB |

So the formula is more pessimistic behind buildings than ray tracing with these low, simple boxes.
Neither was compared with measurements. Repeating the trace with another seed changed the cells behind
buildings by 0.5 dB in the median, and by 4.9 dB or more in one of ten.

Two pitfalls, both covered by tests: boxes whose faces do not share corners have no edges for
diffraction in Sionna (reach fell from 99.8 to 36 %), and cells inside buildings must not leak into
the interpolation at the street.

**The digital twin is never given the map.** It keeps its formula, like a real twin that does not know
the exact propagation. Runs with a map therefore also test how the twin copes with a wrong model.

## Omniverse

`uv run aether6 export-usd --config configs/default.yaml --out city.usda` writes ground, buildings,
stations (coloured by state) and devices at the start of a scenario. It is a snapshot, not a live link.

## Compute backends

`uv run aether6 compute` lists CPU, MPS and CUDA with their availability. The simulator uses the CPU
only: it handles a few hundred devices per step, too few for a GPU to pay off (an assumption, not
measured).

## Sources

[Sionna installation](https://nvlabs.github.io/sionna/installation.html),
[Sionna on PyPI](https://pypi.org/project/sionna/),
[Dr.Jit](https://drjit.readthedocs.io/en/latest/what.html),
[Mitsuba 3](https://mitsuba.readthedocs.io/en/stable/). Checked on 2026-12-29.
