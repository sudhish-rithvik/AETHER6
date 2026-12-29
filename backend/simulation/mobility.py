"""Random waypoint and Gauss-Markov mobility.

Every call draws the same amount of randomness whatever the network does, so two runs that
differ only in their controller see identical trajectories.
"""

from __future__ import annotations

import numpy as np

from .config import DevicesConfig
from .topology import Topology
from .units import FloatArray
from .user_equipment import Devices

GAUSS_MARKOV_MEMORY_S = 10.0


class MobilityModel:
    def __init__(self, config: DevicesConfig, devices: Devices, topology: Topology) -> None:
        classes = [config.classes[k] for k in devices.class_names]
        index = devices.class_index
        kind = np.array([c.mobility for c in classes])[index]
        self.waypoint = kind == "random_waypoint"
        self.markov = kind == "gauss_markov"
        self.low = np.array([c.min_speed_mps for c in classes])[index]
        self.high = np.array([c.max_speed_mps for c in classes])[index]
        self.max_pause = np.array([c.max_pause_s for c in classes])[index]
        self.free = topology.free_points
        self.bounds = np.array([topology.width_m, topology.height_m])

    def initialise(self, devices: Devices, rng: np.random.Generator) -> None:
        n = len(devices)
        targets = self.free[rng.integers(len(self.free), size=n)]
        speed = rng.uniform(self.low, self.high)
        heading = rng.uniform(0, 2 * np.pi, n)
        moving = self.waypoint | self.markov
        devices.waypoint = np.where(self.waypoint[:, None], targets, devices.position)
        devices.speed = np.where(moving, speed, 0.0)
        unit = np.column_stack([np.cos(heading), np.sin(heading)])
        devices.velocity = np.where(self.markov[:, None], unit * speed[:, None], 0.0)

    def step(self, devices: Devices, rng: np.random.Generator, dt: float) -> FloatArray:
        """Move every device and return the distance each one covered."""
        n = len(devices)
        targets = self.free[rng.integers(len(self.free), size=n)]
        speeds = rng.uniform(self.low, self.high)
        pauses = rng.uniform(0, 1, n) * self.max_pause
        noise = rng.normal(size=(n, 2))
        before = devices.position.copy()

        # Random waypoint: go straight to the target, pause, pick the next one
        paused = devices.pause_s > 0
        devices.pause_s = np.maximum(devices.pause_s - dt, 0.0)
        gap = devices.waypoint - devices.position
        distance = np.hypot(*gap.T)
        reach = devices.speed * dt
        walking = self.waypoint & ~paused
        arrive = walking & (distance <= reach)
        travel = walking & ~arrive
        fraction = np.divide(reach, distance, out=np.zeros(n), where=travel)
        devices.position = devices.position + gap * fraction[:, None]
        devices.position[arrive] = devices.waypoint[arrive]
        devices.waypoint[arrive] = targets[arrive]
        devices.speed[arrive] = speeds[arrive]
        devices.pause_s[arrive] = pauses[arrive]

        # Gauss-Markov: velocity with exponential memory, reflected at the area boundary
        if self.markov.any():
            memory = np.exp(-dt / GAUSS_MARKOV_MEMORY_S)
            sigma = (self.low + self.high) / 2 / np.sqrt(2)
            velocity = memory * devices.velocity + np.sqrt(1 - memory**2) * sigma[:, None] * noise
            magnitude = np.hypot(*velocity.T)
            velocity *= np.minimum(1, self.high / np.maximum(magnitude, 1e-9))[:, None]
            position = devices.position + velocity * dt
            outside = (position < 0) | (position > self.bounds)
            velocity = np.where(outside, -velocity, velocity)
            position = np.where(position < 0, -position, position)
            position = np.where(position > self.bounds, 2 * self.bounds - position, position)
            m = self.markov
            devices.position[m] = np.clip(position[m], 0, self.bounds)
            devices.velocity[m] = velocity[m]
            devices.speed[m] = np.hypot(*velocity[m].T)

        moved = np.asarray(np.hypot(*(devices.position - before).T))
        w = self.waypoint
        devices.velocity[w] = (devices.position[w] - before[w]) / dt
        return moved
