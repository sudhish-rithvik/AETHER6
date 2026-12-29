"""Which stations depend on each other: who inherits the load if one fails, and what follows.

A fast estimate on a graph instead of a simulation. Stations are the nodes; the edge from i to j
is the share of j's resources that the devices of i would need there. Backhaul relays make the
relayed station depend on its helper.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from backend.simulation.channel import sinr_linear, spectral_efficiency
from backend.simulation.units import FloatArray

from .state_manager import StateManager

LIMIT = 0.98  # a station above this load counts as the next one to fall


@dataclass(frozen=True)
class Chain:
    station: str
    load_after: FloatArray  # of every station after the first failure alone
    followers: list[str]  # stations that would be overloaded one after the other


@dataclass(frozen=True)
class DependencyGraph:
    ids: list[str]
    load: FloatArray
    spill: FloatArray  # (from, to)
    chains: list[Chain]


def dependencies(state: StateManager, limit: float = LIMIT) -> DependencyGraph:
    engine = state.engine
    bs, ue, radio = engine.stations, engine.devices, engine.config.radio
    n, up = len(bs), bs.active
    level, received = state.expected_power()
    # A device changes cells because its own has failed, which then no longer interferes
    home = ue.serving
    without_home = received.copy()
    without_home[home >= 0, home[home >= 0]] = 0.0
    rate = np.zeros((len(ue), n))
    for j in np.flatnonzero(up):
        seen = np.where((home == j)[:, None], received, without_home)
        sinr = sinr_linear(
            seen, np.full(len(ue), j), bs.activity, engine.conditions.interference_w,
            engine.noise_w, radio.interference_enabled,
        )  # fmt: skip
        rate[:, j] = spectral_efficiency(sinr, radio)
    capacity = np.maximum(bs.available_prb(radio.num_prb, engine.config.health), 1e-9)

    # Split the measured load of each station among its devices, then translate it to the others
    load = state.measured_load.copy()
    on = np.flatnonzero((home >= 0) & (rate[np.arange(len(ue)), np.maximum(home, 0)] > 0))
    weight = np.zeros(len(ue))
    wanted = engine.conditions.demand * ue.on_rate_bps
    weight[on] = wanted[on] / rate[on, home[on]]
    total = np.bincount(home[on], weight[on], minlength=n)
    share = np.zeros(len(ue))
    share[on] = weight[on] / total[home[on]] * load[home[on]]
    need = np.zeros((len(ue), n))
    for d in on:
        i = home[d]
        usable = rate[d] > 0
        need[d, usable] = share[d] * rate[d, i] * capacity[i] / (rate[d, usable] * capacity[usable])
        need[d, i] = share[d]

    def settle(gone: set[int]) -> tuple[FloatArray, FloatArray]:
        """Load of every station once the stations in `gone` are off, and each device's cell."""
        for i in range(n):  # whoever has its traffic carried by a failed station falls with it
            if bs.relay_via[i] in gone:
                gone.add(i)
        open_level = np.where(up, level, -np.inf)
        open_level[:, list(gone)] = -np.inf
        cell = np.where(np.isin(home, list(gone)), open_level.argmax(axis=1), home)
        carried = [d for d in on if np.isfinite(open_level[d, cell[d]])]
        return np.bincount(cell[carried], need[carried, cell[carried]], minlength=n), cell

    spill = np.zeros((n, n))
    chains = []
    for i in range(n):
        if not up[i]:
            continue
        gone = {i}
        after, cell = settle(gone)
        for d in on[home[on] == i]:
            spill[i, cell[d]] += need[d, cell[d]]
        first, followers = after, []
        while len(gone) < int(up.sum()):
            open_load = np.where([j in gone for j in range(n)], 0, after)
            worst = int(np.argmax(open_load))
            if open_load[worst] < limit:
                break
            gone.add(worst)
            followers.append(bs.ids[worst])
            after, _ = settle(gone)
        chains.append(Chain(bs.ids[i], first, followers))
    return DependencyGraph(list(bs.ids), load, spill, chains)
