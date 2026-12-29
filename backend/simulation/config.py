"""Validated configuration for a simulation run.

Every quantity carries its unit in its name. Unknown keys are rejected, so a typo in a
scenario file fails loudly instead of silently falling back to a default.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_CONFIG_BYTES = 1_000_000


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


# Carrier presets. PRB counts for the first two follow 5G NR numerology. The 140 GHz entry is
# exploratory: it is not a standardised 6G band and lies outside the 0.5-100 GHz validity range
# of the 3GPP TR 38.901 path loss expressions used by default.
FREQUENCY_PROFILES: dict[str, dict[str, float]] = {
    "3.5GHz": {
        "carrier_frequency_ghz": 3.5,
        "bandwidth_mhz": 100.0,
        "num_prb": 273,
        "prb_bandwidth_khz": 360.0,
        "array_gain_db": 0.0,
    },
    "28GHz": {
        "carrier_frequency_ghz": 28.0,
        "bandwidth_mhz": 400.0,
        "num_prb": 264,
        "prb_bandwidth_khz": 1440.0,
        "array_gain_db": 20.0,
    },
    "140GHz-exploratory": {
        "carrier_frequency_ghz": 140.0,
        "bandwidth_mhz": 1000.0,
        "num_prb": 660,
        "prb_bandwidth_khz": 1440.0,
        "array_gain_db": 30.0,
    },
}


class RadioConfig(Model):
    """Radio parameters. Fields taken from `profile` can be overridden individually."""

    profile: Literal["3.5GHz", "28GHz", "140GHz-exploratory"] = "3.5GHz"
    carrier_frequency_ghz: float = Field(gt=0.1, le=300)
    bandwidth_mhz: float = Field(gt=0)
    num_prb: int = Field(gt=0)
    prb_bandwidth_khz: float = Field(gt=0)
    array_gain_db: float = Field(ge=0, description="Applied to wanted and interfering links alike")
    noise_figure_db: float = Field(7.0, ge=0)
    ue_antenna_gain_dbi: float = 0.0
    shadowing_enabled: bool = True
    fading_enabled: bool = True
    fading_diversity_order: float = Field(
        8.0, gt=0, description="Gamma shape of the tick-averaged fading power; 1 = Rayleigh"
    )
    interference_enabled: bool = True
    loss_map: str | None = Field(
        None,
        pattern=r"^[A-Za-z0-9_-]{1,64}$",
        description="Path loss from maps/<name>.npz instead of formula and shadowing",
    )
    control_overhead_activity: float = Field(
        0.05, ge=0, le=1, description="Fraction of power an awake but idle cell still radiates"
    )
    # Link abstraction: SE = min(a * log2(1 + SINR), SE_max), and 0 below SINR_min
    shannon_attenuation: float = Field(0.6, gt=0, le=1)
    max_spectral_efficiency: float = Field(7.4, gt=0)
    min_sinr_db: float = -10.0
    signalling_overhead: float = Field(0.14, ge=0, lt=1)

    @model_validator(mode="before")
    @classmethod
    def _fill_from_profile(cls, data: Any) -> Any:
        if isinstance(data, dict):
            preset = FREQUENCY_PROFILES.get(data.get("profile", "3.5GHz"))
            if preset:
                return {**preset, **data}
        return data

    @model_validator(mode="after")
    def _prbs_fit(self) -> RadioConfig:
        if self.occupied_bandwidth_hz > self.bandwidth_mhz * 1e6 * (1 + 1e-9):
            raise ValueError("num_prb * prb_bandwidth_khz exceeds bandwidth_mhz")
        return self

    @property
    def occupied_bandwidth_hz(self) -> float:
        return self.num_prb * self.prb_bandwidth_khz * 1e3


class PropagationConfig(Model):
    """PL(d) = FSPL(1 m) + offset + 10 n log10(d) + X_sigma, for LOS and NLOS links."""

    los_exponent: float = Field(gt=0)
    los_offset_db: float = 0.0
    los_shadowing_db: float = Field(ge=0)
    nlos_exponent: float = Field(gt=0)
    nlos_offset_db: float = 0.0
    nlos_shadowing_db: float = Field(ge=0)
    decorrelation_distance_m: float = Field(gt=0)


class PowerConfig(Model):
    """P = P_static + alpha * P_tx_radiated + P_processing while awake."""

    static_power_w: float = Field(ge=0)
    processing_power_w: float = Field(ge=0)
    amplifier_slope: float = Field(ge=0)
    sleep_power_w: float = Field(ge=0)
    failed_power_w: float = Field(
        ge=0, description="Kept non-zero so that an outage never looks like an energy saving"
    )


class CellClassConfig(Model):
    tx_power_dbm: float = Field(le=60)
    min_tx_power_dbm: float
    max_tx_power_dbm: float = Field(le=60)
    antenna_gain_dbi: float
    height_m: float = Field(gt=0)
    backhaul_capacity_mbps: float = Field(gt=0)
    backhaul_delay_ms: float = Field(ge=0)
    relay_capacity_mbps: float = Field(
        0, ge=0, description="Wireless link to a neighbour, usable when the own backhaul fails"
    )
    wake_delay_s: float = Field(ge=0)
    propagation: PropagationConfig
    power: PowerConfig

    @model_validator(mode="after")
    def _power_range(self) -> CellClassConfig:
        if not self.min_tx_power_dbm <= self.tx_power_dbm <= self.max_tx_power_dbm:
            raise ValueError("tx_power_dbm must lie within [min_tx_power_dbm, max_tx_power_dbm]")
        return self


# Path loss: 3GPP TR 38.901 v14.0.0 Table 7.4.1-1 (UMa/UMi LOS PL1 and optional NLOS).
# Decorrelation: Table 7.5-6. Power: EARTH D2.3 Table 8, one transceiver chain; its P0 is split
# here into static + processing, which is our assumption and does not change the total.
def _macro() -> CellClassConfig:
    return CellClassConfig(
        tx_power_dbm=43.0,
        min_tx_power_dbm=33.0,
        max_tx_power_dbm=46.0,
        antenna_gain_dbi=8.0,
        height_m=25.0,
        backhaul_capacity_mbps=1000.0,
        backhaul_delay_ms=2.0,
        relay_capacity_mbps=300.0,
        wake_delay_s=30.0,
        propagation=PropagationConfig(
            los_exponent=2.2,
            los_offset_db=-4.4,
            los_shadowing_db=4.0,
            nlos_exponent=3.0,
            nlos_shadowing_db=7.8,
            decorrelation_distance_m=50.0,
        ),
        power=PowerConfig(
            static_power_w=100.0,
            processing_power_w=30.0,
            amplifier_slope=4.7,
            sleep_power_w=75.0,
            failed_power_w=75.0,
        ),
    )


def _small() -> CellClassConfig:
    return CellClassConfig(
        tx_power_dbm=38.0,
        min_tx_power_dbm=24.0,
        max_tx_power_dbm=38.0,
        antenna_gain_dbi=5.0,
        height_m=10.0,
        backhaul_capacity_mbps=500.0,
        backhaul_delay_ms=3.0,
        relay_capacity_mbps=150.0,
        wake_delay_s=10.0,
        propagation=PropagationConfig(
            los_exponent=2.1,
            los_shadowing_db=4.0,
            nlos_exponent=3.19,
            nlos_shadowing_db=8.2,
            decorrelation_distance_m=13.0,
        ),
        power=PowerConfig(
            static_power_w=43.0,
            processing_power_w=13.0,
            amplifier_slope=2.6,
            sleep_power_w=39.0,
            failed_power_w=39.0,
        ),
    )


class Position(Model):
    x_m: float
    y_m: float


class Building(Model):
    x_min_m: float
    y_min_m: float
    x_max_m: float
    y_max_m: float

    @model_validator(mode="after")
    def _ordered(self) -> Building:
        if self.x_min_m >= self.x_max_m or self.y_min_m >= self.y_max_m:
            raise ValueError("building minimum corner must be below its maximum corner")
        return self


class BuildingsConfig(Model):
    layout: Literal["none", "random", "manhattan", "explicit"] = "random"
    count: int = Field(25, ge=0, le=500, description="random: total; manhattan: blocks per side")
    min_size_m: float = Field(30.0, gt=0)
    max_size_m: float = Field(80.0, gt=0)
    street_width_m: float = Field(30.0, gt=0)
    explicit: tuple[Building, ...] = ()

    @model_validator(mode="after")
    def _sizes(self) -> BuildingsConfig:
        if self.min_size_m > self.max_size_m:
            raise ValueError("min_size_m must not exceed max_size_m")
        return self


class TopologyConfig(Model):
    area_width_m: float = Field(1000.0, gt=0)
    area_height_m: float = Field(1000.0, gt=0)
    layout: Literal["hex", "grid", "random", "explicit"] = "hex"
    num_macro: int = Field(7, ge=0, le=200)
    num_small: int = Field(0, ge=0, le=500)
    inter_site_distance_m: float = Field(350.0, gt=0, description="hex layout only")
    min_separation_m: float = Field(60.0, ge=0, description="random placement only")
    macro_positions: tuple[Position, ...] = ()
    small_positions: tuple[Position, ...] = ()
    macro: CellClassConfig = Field(default_factory=_macro)
    small: CellClassConfig = Field(default_factory=_small)
    buildings: BuildingsConfig = Field(default_factory=BuildingsConfig)

    @model_validator(mode="after")
    def _counts(self) -> TopologyConfig:
        if self.num_macro + self.num_small < 1:
            raise ValueError("at least one base station is required")
        if self.layout == "explicit" and len(self.macro_positions) != self.num_macro:
            raise ValueError("explicit layout needs exactly num_macro macro_positions")
        if self.small_positions and len(self.small_positions) != self.num_small:
            raise ValueError("small_positions must have exactly num_small entries")
        for p in (*self.macro_positions, *self.small_positions):
            if not (0 <= p.x_m <= self.area_width_m and 0 <= p.y_m <= self.area_height_m):
                raise ValueError("base station position lies outside the simulation area")
        return self


class DeviceClassConfig(Model):
    count: int = Field(ge=0, le=20_000)
    mobility: Literal["static", "random_waypoint", "gauss_markov"] = "static"
    min_speed_mps: float = Field(0.5, gt=0)
    max_speed_mps: float = Field(1.5, gt=0)
    max_pause_s: float = Field(0.0, ge=0)
    # On/off source: Poisson packet arrivals while on, silent while off
    on_rate_mbps: float = Field(ge=0)
    mean_on_s: float = Field(30.0, gt=0)
    mean_off_s: float = Field(0.0, ge=0)
    packet_size_bytes: float = Field(1500.0, gt=0)
    buffer_mbit: float = Field(20.0, gt=0)
    priority: int = Field(1, ge=0, le=9, description="0 is served first")
    min_throughput_mbps: float = Field(0.0, ge=0)
    max_latency_ms: float = Field(100.0, gt=0)

    @model_validator(mode="after")
    def _speeds(self) -> DeviceClassConfig:
        if self.min_speed_mps > self.max_speed_mps:
            raise ValueError("min_speed_mps must not exceed max_speed_mps")
        return self


def _device_classes() -> dict[str, DeviceClassConfig]:
    return {
        "mobile_ue": DeviceClassConfig(
            count=65,
            mobility="random_waypoint",
            min_speed_mps=0.8,
            max_speed_mps=14.0,
            max_pause_s=20.0,
            on_rate_mbps=3.0,
            mean_on_s=40.0,
            mean_off_s=20.0,
            min_throughput_mbps=1.0,
        ),
        "static_ue": DeviceClassConfig(
            count=30, on_rate_mbps=5.0, mean_on_s=60.0, mean_off_s=30.0, min_throughput_mbps=1.0
        ),
        "emergency": DeviceClassConfig(
            count=5,
            mobility="random_waypoint",
            min_speed_mps=1.0,
            max_speed_mps=20.0,
            on_rate_mbps=1.0,
            packet_size_bytes=500.0,
            buffer_mbit=2.0,
            priority=0,
            min_throughput_mbps=0.5,
            max_latency_ms=50.0,
        ),
        "iot": DeviceClassConfig(
            count=50,
            on_rate_mbps=0.01,
            packet_size_bytes=200.0,
            buffer_mbit=0.1,
            priority=2,
            max_latency_ms=1000.0,
        ),
    }


class DevicesConfig(Model):
    classes: dict[str, DeviceClassConfig] = Field(default_factory=_device_classes)
    height_m: float = Field(1.5, gt=0)
    hotspot_fraction: float = Field(0.0, ge=0, le=1)
    num_hotspots: int = Field(2, ge=1)
    hotspot_sigma_m: float = Field(50.0, gt=0)

    @model_validator(mode="after")
    def _some_devices(self) -> DevicesConfig:
        if sum(c.count for c in self.classes.values()) < 1:
            raise ValueError("at least one device is required")
        return self


class TrafficConfig(Model):
    scale: float = Field(1.0, ge=0)
    daily_amplitude: float = Field(
        0.0, ge=0, le=1, description="Sinusoidal modulation: 1 + A sin(2 pi t / period)"
    )
    daily_period_s: float = Field(600.0, gt=0)


class AssociationConfig(Model):
    min_rsrp_dbm: float = -120.0
    handover_hysteresis_db: float = Field(3.0, ge=0)
    time_to_trigger_s: float = Field(
        0.0,
        ge=0,
        description="Extra wait after the first tick on which a neighbour is better. Real networks "
        "decide in well under a second, so one 1 s tick is already a slow decision",
    )
    handover_interruption_s: float = Field(0.05, ge=0)
    reattach_delay_s: float = Field(
        3.0, ge=0, description="Time to find a new cell after losing one abruptly"
    )


class SchedulerConfig(Model):
    policy: Literal["equal_resource", "equal_rate"] = "equal_resource"
    processing_delay_ms: float = Field(4.0, ge=0)
    max_latency_ms: float = Field(10_000.0, gt=0, description="Cap on the latency estimate")


class HealthConfig(Model):
    """How degrading equipment behaves, and how noisy its sensors are."""

    max_power_loss_db: float = Field(6.0, ge=0)
    max_resource_loss: float = Field(0.5, ge=0, lt=1)
    health_sensor_noise: float = Field(0.03, ge=0)
    base_temperature_c: float = 40.0
    load_temperature_c: float = 15.0
    fault_temperature_c: float = 35.0
    temperature_noise_c: float = Field(1.0, ge=0)


class OverloadConfig(Model):
    """Overload failures: a station that stays saturated for too long shuts down and restarts.

    This lets one failure cause others, because neighbours inherit the load. Off by default. The
    figures are assumptions for experiments, not taken from real equipment.
    """

    enabled: bool = False
    load_threshold: float = Field(0.98, gt=0, le=1)
    time_to_trip_s: float = Field(60.0, gt=0, description="Time above the threshold, net of rest")
    restart_s: float = Field(90.0, gt=0)


class TelemetryConfig(Model):
    interval_s: float = Field(1.0, gt=0)
    history_window_s: float = Field(120.0, gt=0, description="In-memory rolling window")


class Event(Model):
    time_s: float = Field(ge=0)
    duration_s: float | None = Field(None, gt=0, description="None: lasts until the run ends")


class FailureEvent(Event):
    type: Literal["bs_failure"]
    target: str


class DegradationEvent(Event):
    """Health falls from 1 as 1 - (t / time_to_failure_s) ** shape; the station fails at
    failure_health.

    With the defaults it falls in a straight line and fails after time_to_failure_s. duration_s, if
    set, is the repair time counted from the start of the degradation.
    """

    type: Literal["bs_degradation"]
    target: str
    time_to_failure_s: float = Field(gt=0)
    shape: float = Field(1.0, ge=0.2, le=5, description="Above 1: slow at first, then sudden")
    failure_health: float = Field(0.0, ge=0, lt=1, description="Not visible in telemetry")
    lowest_health: float = Field(
        0.0, ge=0, le=1, description="Above failure_health: a fault that never becomes a failure"
    )
    sensor_visibility: float = Field(
        1.0, ge=0, le=1, description="Share of the damage that the health sensors notice"
    )


class BackhaulEvent(Event):
    type: Literal["backhaul_degradation"]
    target: str
    capacity_factor: float = Field(ge=0, le=1, description="0 = link down")


class InterferenceEvent(Event):
    type: Literal["interference"]
    position: Position
    power_dbm: float = Field(le=60, description="EIRP spread evenly over the occupied bandwidth")
    height_m: float = Field(10.0, gt=0)


class TrafficEvent(Event):
    type: Literal["traffic_scale"]
    factor: float = Field(ge=0)
    center: Position | None = None
    radius_m: float | None = Field(None, gt=0)

    @model_validator(mode="after")
    def _region(self) -> TrafficEvent:
        if (self.center is None) != (self.radius_m is None):
            raise ValueError("center and radius_m must be given together")
        return self


class SleepEvent(Event):
    """Puts a station to sleep; wakes it after duration_s (plus its wake-up delay)."""

    type: Literal["bs_sleep"]
    target: str


AnyEvent = Annotated[
    FailureEvent | DegradationEvent | BackhaulEvent | InterferenceEvent | TrafficEvent | SleepEvent,
    Field(discriminator="type"),
]


class SimulationConfig(Model):
    name: str = Field("default", pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    description: str = ""
    seed: int = Field(42, ge=0)
    time_step_s: float = Field(1.0, gt=0, le=10)
    duration_s: float = Field(600.0, gt=0)
    warmup_s: float = Field(10.0, ge=0, description="Excluded from summary metrics")
    radio: RadioConfig = Field(default_factory=lambda: RadioConfig.model_validate({}))
    topology: TopologyConfig = Field(default_factory=TopologyConfig)
    devices: DevicesConfig = Field(default_factory=DevicesConfig)
    traffic: TrafficConfig = Field(default_factory=TrafficConfig)
    association: AssociationConfig = Field(default_factory=AssociationConfig)
    scheduler: SchedulerConfig = Field(default_factory=SchedulerConfig)
    health: HealthConfig = Field(default_factory=HealthConfig)
    overload: OverloadConfig = Field(default_factory=OverloadConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
    events: tuple[AnyEvent, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> SimulationConfig:
        if self.warmup_s >= self.duration_s:
            raise ValueError("warmup_s must be shorter than duration_s")
        for name, value in (
            ("duration_s", self.duration_s),
            ("telemetry.interval_s", self.telemetry.interval_s),
        ):
            ratio = value / self.time_step_s
            if ratio < 1 - 1e-9 or abs(ratio - round(ratio)) > 1e-6:
                raise ValueError(f"{name} must be a whole multiple of time_step_s")
        ids = set(self.base_station_ids)
        for event in self.events:
            target = getattr(event, "target", None)
            if target is not None and target not in ids:
                raise ValueError(f"event targets unknown base station {target!r}")
        return self

    @property
    def base_station_ids(self) -> list[str]:
        total = self.topology.num_macro + self.topology.num_small
        return [f"BS-{i + 1:03d}" for i in range(total)]

    @property
    def num_steps(self) -> int:
        return round(self.duration_s / self.time_step_s)

    def digest(self) -> str:
        """Hash of the full resolved configuration, used to trace results to their inputs."""
        payload = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()


def load_config(path: Path | str, overrides: dict[str, Any] | None = None) -> SimulationConfig:
    """Load YAML and apply dotted-key overrides, e.g. {"radio.profile": "28GHz"}."""
    path = Path(path)
    if path.stat().st_size > MAX_CONFIG_BYTES:
        raise ValueError(f"{path} is larger than {MAX_CONFIG_BYTES} bytes")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    # Fill partial cell/device class sections from their defaults, so that a scenario file can
    # change one field of a class without restating the rest of it.
    base = {
        "topology": {"macro": _macro().model_dump(), "small": _small().model_dump()},
        "devices": {"classes": {k: v.model_dump() for k, v in _device_classes().items()}},
    }
    merged = _deep_merge(base, data)
    for key, value in (overrides or {}).items():
        node = merged
        *parents, leaf = key.split(".")
        for parent in parents:
            node = node.setdefault(parent, {})
            if not isinstance(node, dict):
                raise ValueError(f"cannot override {key!r}: {parent!r} is not a section")
        node[leaf] = value
    return SimulationConfig.model_validate(merged)


def _deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in extra.items():
        current = out.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            out[key] = _deep_merge(current, value)
        else:
            out[key] = value
    return out
