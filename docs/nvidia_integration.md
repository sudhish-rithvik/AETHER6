# NVIDIA integration

Planned for Phase 8. Nothing is implemented, and the core never depends on it.

Checked on 2026-12-29 in the official installation guides and on PyPI:

| Item | Finding |
|---|---|
| Sionna | Version 2.2.1, Apache-2.0, Python 3.11 or later, PyTorch 2.9 or later; Ubuntu 24.04 recommended |
| macOS / Apple Silicon | **Not mentioned** in the Sionna documentation. Untested here |
| Sionna RT without a GPU | Needs LLVM through Dr.Jit (18 or later; `brew install llvm` on macOS) |
| Dr.Jit on Apple GPUs | Has a Metal backend. Whether Sionna RT uses it is not documented |

Plan: test Sionna RT on this Mac's CPU first. If it works, compare its path loss maps with
`channel.py` for the same geometry. Otherwise run it on a Linux machine with an NVIDIA GPU and import
the resulting maps as files.

AI Aerial and the Aerial Omniverse Digital Twin need compatible NVIDIA infrastructure. Developer
program membership helps with access to software and documentation; which of these it includes
should be checked in the program portal before Phase 8.

Sources: [Sionna installation](https://nvlabs.github.io/sionna/installation.html),
[Sionna on PyPI](https://pypi.org/project/sionna/),
[Dr.Jit](https://drjit.readthedocs.io/en/latest/what.html),
[Mitsuba 3](https://mitsuba.readthedocs.io/en/stable/).
