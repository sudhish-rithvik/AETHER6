"""Downlink resource scheduling, backhaul sharing and latency estimation."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .units import BoolArray, FloatArray, IntArray


def water_fill(demand: FloatArray, weight: FloatArray, capacity: float) -> FloatArray:
    """Weighted max-min fair shares: no share exceeds its demand, nor their sum the capacity."""
    share = np.zeros_like(demand)
    open_ = demand > 0
    left = capacity
    while left > 1e-12 * max(capacity, 1.0) and open_.any():
        level = left / weight[open_].sum()
        satisfied = open_ & (demand <= level * weight * (1 + 1e-12))
        if not satisfied.any():
            share[open_] = level * weight[open_]
            break
        share[satisfied] = demand[satisfied]
        left -= float(demand[satisfied].sum())
        open_ &= ~satisfied
    return share


def _by_priority(
    demand: FloatArray, weight: FloatArray, priority: IntArray, capacity: float
) -> FloatArray:
    """Strict priority between levels, weighted max-min fairness within one."""
    share = np.zeros_like(demand)
    for level in np.unique(priority):
        members = priority == level
        share[members] = water_fill(demand[members], weight[members], capacity)
        capacity = max(capacity - float(share[members].sum()), 0.0)
    return share


@dataclass(frozen=True)
class Schedule:
    served_bits: FloatArray  # per device
    prb: FloatArray  # per device, averaged over the tick
    prb_utilisation: FloatArray  # per station, of the PRBs it currently has available
    backhaul_utilisation: FloatArray


def schedule(
    backlog_bits: FloatArray,
    serving: IntArray,
    prb_rate_bps: FloatArray,
    priority: IntArray,
    available_prb: FloatArray,
    backhaul_bps: FloatArray,
    dt: float,
    policy: str = "equal_resource",
    airtime: FloatArray | None = None,
) -> Schedule:
    """Share each station's PRBs, then its backhaul, among the devices with queued data.

    `airtime` is the fraction of the tick a device can be served (below 1 after a handover).
    PRB shares are fractional because a tick spans many scheduling slots.
    """
    served = np.zeros(len(backlog_bits))
    prb = np.zeros(len(backlog_bits))
    n_sites = len(available_prb)
    used = np.zeros(n_sites)
    airtime = np.ones(len(backlog_bits)) if airtime is None else airtime
    eligible = (backlog_bits > 0) & (serving >= 0) & (prb_rate_bps > 0) & (airtime > 0)
    for site in range(n_sites):
        members = np.flatnonzero(eligible & (serving == site))
        if len(members) == 0 or available_prb[site] <= 0 or backhaul_bps[site] <= 0:
            continue
        bits_per_prb = prb_rate_bps[members] * dt
        # A device absent for part of the tick can use at most the remaining share of the grid
        demand = np.minimum(
            backlog_bits[members] / bits_per_prb, available_prb[site] * airtime[members]
        )
        weight = np.ones(len(members)) if policy == "equal_resource" else 1 / bits_per_prb
        share = _by_priority(demand, weight, priority[members], available_prb[site])
        bits = share * bits_per_prb
        limit = backhaul_bps[site] * dt
        if bits.sum() > limit:
            bits = _by_priority(bits, np.ones(len(members)), priority[members], limit)
        served[members] = np.minimum(bits, backlog_bits[members])
        prb[members] = served[members] / bits_per_prb
        used[site] = prb[members].sum()
    carried = np.bincount(serving[serving >= 0], served[serving >= 0], minlength=n_sites)
    return Schedule(
        served_bits=served,
        prb=prb,
        prb_utilisation=np.divide(
            used, available_prb, out=np.zeros(n_sites), where=available_prb > 0
        ),
        backhaul_utilisation=np.divide(
            carried, backhaul_bps * dt, out=np.zeros(n_sites), where=backhaul_bps > 0
        ),
    )


def estimate_latency(
    connected: BoolArray,
    serving: IntArray,
    queue_bits: FloatArray,
    served_bits: FloatArray,
    packet_bits: FloatArray,
    prb_rate_bps: FloatArray,
    available_prb: FloatArray,
    result: Schedule,
    backhaul_bps: FloatArray,
    backhaul_delay_s: FloatArray,
    processing_delay_s: float,
    max_latency_s: float,
    dt: float,
) -> FloatArray:
    """Mean one-way packet delay in seconds; NaN for devices without a usable connection.

    Sum of: fixed processing and backhaul delay; sojourn time S / (1 - rho) of an M/G/1
    processor-sharing queue on the radio link and on the backhaul (sub-tick queueing); and the
    time needed to drain the backlog left after this tick at the current service rate.
    """
    site = np.maximum(serving, 0)

    def sharing(size: FloatArray, rate: FloatArray, load: FloatArray) -> FloatArray:
        service = np.divide(size, rate, out=np.full(len(size), np.inf), where=rate > 0)
        return np.asarray(service / (1 - np.minimum(load, 0.99)))

    radio = sharing(packet_bits, prb_rate_bps * available_prb[site], result.prb_utilisation[site])
    transport = sharing(packet_bits, backhaul_bps[site], result.backhaul_utilisation[site])
    drain = np.divide(
        queue_bits * dt,
        served_bits,
        out=np.where(queue_bits > 0, np.inf, 0.0),
        where=served_bits > 0,
    )
    total = processing_delay_s + backhaul_delay_s[site] + radio + transport + drain
    return np.where(connected, np.minimum(total, max_latency_s), np.nan)
