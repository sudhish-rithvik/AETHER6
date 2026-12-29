export type Status = "idle" | "ready" | "running" | "paused" | "stopped" | "finished" | "error";

export interface SimulationState {
  run_id: string;
  status: Status;
  error: string | null;
  name: string | null;
  seed: number | null;
  time_s: number;
  duration_s: number;
  speed: number;
  controller: string;
  manual_actions: number;
}

export type StationMode = "active" | "sleeping" | "waking" | "failed";

export interface Station {
  base_station_id: string;
  cell_type: "macro" | "small";
  x_m: number;
  y_m: number;
  state: StationMode;
  tx_power_dbm: number;
  connected_devices: number;
  resource_utilisation: number;
  available_bandwidth_mhz: number;
  offered_traffic_mbps: number;
  throughput_mbps: number;
  queue_mbit: number;
  packet_loss_ratio: number;
  latency_ms: number | null;
  sinr_p10_db: number | null;
  sinr_p50_db: number | null;
  power_w: number;
  backhaul_utilisation: number;
  backhaul_capacity_mbps: number;
  backhaul_relay: string;
  cell_offset_db: number;
  health_reading: number | null;
  temperature_c: number | null;
}

/** Column-oriented: entry i of every array describes the same device. */
export interface Devices {
  device_id: string[];
  device_type: string[];
  priority: number[];
  x_m: number[];
  y_m: number[];
  base_station_id: string[];
  service_available: boolean[];
}

export interface Frame {
  simulation: SimulationState;
  base_stations: Station[];
  devices: Devices | null;
}

export interface NetworkRow {
  timestamp_s: number;
  active_base_stations: number;
  sleeping_base_stations: number;
  failed_base_stations: number;
  connected_devices: number;
  availability: number;
  critical_availability: number | null;
  qos_satisfied_ratio: number;
  offered_traffic_mbps: number;
  throughput_mbps: number;
  packet_loss_ratio: number;
  latency_mean_ms: number | null;
  latency_p95_ms: number | null;
  power_w: number;
  energy_efficiency_kbit_per_j: number;
  handovers: number;
  dropped_connections: number;
}

export interface LogEntry {
  time_s: number;
  type: string;
  target: string;
  detail: string;
}

export interface Incident {
  id: number;
  kind: string;
  station: string;
  opened_s: number;
  closed_s: number | null;
  evidence: string;
}

export interface ControllerAction {
  time_s: number;
  kind: string;
  station: string;
  value: number | string | null;
  reason: string;
  incident: number | null;
  outcome: string;
}

export interface Predictions {
  time_s: number;
  failure_horizon_s: number;
  failure_threshold: number;
  load_horizons_s: number[];
  stations: {
    base_station_id: string;
    failure_probability: number | null;
    load: (number | null)[];
    load_upper: (number | null)[];
    anomaly: number | null;
  }[];
}

export interface FailureResult {
  pr_auc: number;
  pr_auc_interval: [number, number];
  precision: number;
  recall: number;
  prevalence: number;
  calibrated: { calibration_error: number };
  events: {
    all: {
      failures: number;
      detected: number;
      median_lead_s: number | null;
      false_alarms_per_station_hour: number;
    };
  };
}

export interface ModelReport {
  dataset: string;
  runs: Record<"train" | "validation" | "test", number>;
  failure_horizon_s: number;
  failure: Record<string, FailureResult>;
  load: Record<string, Record<"10s" | "30s" | "60s", { mae: number; rmse: number }>>;
  anomaly: Record<
    string,
    { roc_auc: number; false_alarm_rate: number; recall: Record<string, number> }
  >;
}

export interface TwinState {
  time_s: number | null;
  error: number | null;
  max_error: number;
  confidence: number;
  degraded: boolean;
  checks: {
    time_s: number;
    error: number;
    load_error: number;
    persistence_load_error: number | null;
  }[];
}

export interface WhatIfAction {
  kind: string;
  station: string;
  value: number | string | null;
}

export interface Evaluation {
  time_s: number;
  horizon_s: number;
  futures: number;
  confidence: number;
  degraded: boolean;
  assumed_failures: Record<string, number>;
  base_station_ids: string[];
  options: {
    name: string;
    metrics: Record<string, number | null>;
    change: Record<string, { mean: number | null; low: number | null; high: number | null }>;
    station_load: number[];
  }[];
}

export interface TopologyStation {
  id: string;
  cell_type: "macro" | "small";
  x_m: number;
  y_m: number;
  min_tx_power_dbm: number;
  max_tx_power_dbm: number;
}

export interface Topology {
  run_id: string;
  width_m: number;
  height_m: number;
  buildings: [number, number, number, number][];
  base_stations: TopologyStation[];
}

export interface Coverage {
  columns: number;
  rows: number;
  server: number[];
  sinr_db: (number | null)[];
}

/** Rough estimate from the digital twin; loads are shares of a station's resources. */
export interface Dependencies {
  time_s: number;
  overload_limit: number;
  base_station_ids: string[];
  load: number[];
  spill: number[][];
  chains: { station: string; load_after: number[]; followers: string[] }[];
}

export interface Savings {
  time_s: number;
  degraded: boolean;
  options: {
    name: string;
    actions: { kind: string; station: string; value: number | string | null }[];
    saved_w: number;
    quality_change: number;
    peak_load: number;
    failure_loss: number | null;
    problem: string | null;
  }[];
}

/** Utility of one option, in points: percent of all devices with their quality target met. */
export interface DecisionOption {
  name: string;
  utility: number;
  benefit: number;
  energy: number;
  cost: number;
  risk: number;
  parts: Record<string, number>;
  violation: string | null;
}

export interface Decision {
  id: number;
  time_s: number;
  trigger: string;
  mode: "twin" | "rules" | "energy" | "precaution";
  chosen: string;
  explanation: string;
  actions: { kind: string; station: string; value: number | string | null }[];
  options: DecisionOption[];
  confidence: number;
  status: "no action" | "executed" | "proposed" | "expired" | "rolled back";
  verification: { time_s: number; expected: number; observed: number; verdict: string } | null;
}

export type SimulationEvent = {
  type: string;
  time_s: number;
  duration_s?: number | null;
  target?: string;
  [key: string]: unknown;
};

/** Only the parts of the configuration that the interface edits; the rest passes through. */
export interface Config {
  name: string;
  description: string;
  seed: number;
  duration_s: number;
  warmup_s: number;
  radio: { profile: string; [key: string]: unknown };
  topology: {
    layout: string;
    num_macro: number;
    num_small: number;
    inter_site_distance_m: number;
    [key: string]: unknown;
  };
  devices: {
    classes: Record<string, { count: number; on_rate_mbps: number; [key: string]: unknown }>;
    [key: string]: unknown;
  };
  traffic: { scale: number; daily_amplitude: number; [key: string]: unknown };
  events: SimulationEvent[];
  [key: string]: unknown;
}

export interface Preset {
  id: string;
  name: string;
  description: string;
  config: Config;
}

export interface SavedScenario {
  id: number;
  name: string;
  config: Config;
  updated_at: string;
}

export interface StoredRun {
  id: string;
  name: string;
  seed: number;
  controller: string;
  status: Status;
  created_at: string;
  simulated_s: number;
  manual_actions: number;
  summary: Record<string, number | null> | null;
}

export type ExperimentStatus =
  | "created"
  | "running"
  | "cancelling"
  | "cancelled"
  | "interrupted"
  | "finished"
  | "failed";

export interface Experiment {
  id: number;
  name: string;
  status: ExperimentStatus;
  error: string | null;
  finished: number;
  total: number;
  created_at: string;
  controllers: string[];
  proposed: string;
  cases: string[];
  seeds: number;
  first_seed: number;
}

export interface ExperimentRequest {
  name: string;
  question: string;
  controllers: string[];
  proposed: string;
  first_seed: number;
  seeds: number;
  duration_s: number | null;
  cases: { preset: string; conditions: "fixed" | "random" }[];
}

export interface Difference {
  mean: number;
  low: number;
  high: number;
  n: number;
  p: number;
  p_adjusted: number;
}

export interface MetricResult {
  controllers: Record<string, { mean: number; sd: number | null; n: number }>;
  proposed_minus: Record<string, Difference>;
}

export interface ExperimentResults {
  proposed: string;
  controllers: string[];
  git_commit: string | null;
  labels: Record<string, string>;
  metrics: Record<string, { label: string; unit: string; better: 1 | -1 }>;
  cases: Record<string, { seeds: number[]; metrics: Record<string, MetricResult> }>;
}
