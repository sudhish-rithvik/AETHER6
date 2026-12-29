"""Where numerical work can run. The simulator itself always uses the CPU through NumPy."""

from __future__ import annotations

import importlib.util
import os
import platform
from dataclasses import dataclass
from typing import Literal

Kind = Literal["cpu", "mps", "cuda", "remote"]
KINDS: tuple[Kind, ...] = ("cpu", "mps", "cuda", "remote")


@dataclass(frozen=True)
class Backend:
    kind: Kind
    available: bool
    detail: str


def backends() -> list[Backend]:
    cpu = Backend("cpu", True, f"{platform.machine()}, {os.cpu_count()} cores")
    remote = Backend("remote", False, "interface only: no remote service is implemented")
    if importlib.util.find_spec("torch") is None:
        missing = "needs PyTorch: uv sync --extra deep"
        return [cpu, Backend("mps", False, missing), Backend("cuda", False, missing), remote]
    import torch

    cuda = torch.cuda.is_available()
    mps = torch.backends.mps.is_available()
    return [
        cpu,
        Backend("mps", mps, "Apple GPU" if mps else "no Apple GPU"),
        Backend("cuda", cuda, torch.cuda.get_device_name(0) if cuda else "no NVIDIA GPU"),
        remote,
    ]


def select(wanted: str = "cpu") -> Kind:
    """A usable backend. "auto" prefers CUDA, then MPS; anything else must be available."""
    found = {b.kind: b for b in backends()}
    if wanted == "auto":
        return next(k for k in ("cuda", "mps", "cpu") if found[k].available)
    if wanted not in found:
        raise ValueError(
            f"unknown compute backend {wanted!r}; choose from auto, {', '.join(found)}"
        )
    chosen = found[wanted]
    if not chosen.available:
        raise ValueError(f"compute backend {wanted!r} is not available: {chosen.detail}")
    return chosen.kind
