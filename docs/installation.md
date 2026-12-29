# Installation

Developed and tested on macOS 27 with an Apple M5. Linux should work but has not been tried. Windows
needs WSL, because of the `Makefile`.

| Needed | For |
|---|---|
| [uv](https://docs.astral.sh/uv/) | Everything; it also installs Python 3.12 |
| Node.js 22 or newer | The dashboard. `make setup-node` installs it inside the project |
| Google Chrome | Browser tests only |

```bash
git clone https://github.com/sudhish-rithvik/AETHER6.git
cd AETHER6
make setup        # everything, about 1.5 GB because of PyTorch
make run          # a first simulation
make setup-node   # only without Node.js
make serve        # dashboard at http://127.0.0.1:8000
```

`uv sync` instead of `make setup` installs the core alone. Optional parts, for example
`uv sync --extra report`:

| Extra | Adds |
|---|---|
| `report` | Figures of experiments |
| `rl` | [Reinforcement learning](reinforcement_learning.md) |
| `deep` | GRU and LSTM predictors |
| `sionna` | [Ray tracing with NVIDIA Sionna RT](nvidia_integration.md); no NVIDIA hardware needed |

`uv sync` and `uv run` remove extras that are not named. After `uv sync --extra rl` use
`uv run --no-sync`, or install all of them.

Not included in the download, because they can be made again: prediction models (`make models`, less
than 10 minutes), learned policies (`aether6 train-rl`, about 25 minutes each) and ray-traced maps
(`aether6 ray-trace`, seconds). Everything else works without them.

Server settings are listed in [`.env.example`](../.env.example).
