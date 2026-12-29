import type { LogEntry, WhatIfAction } from "../types/api";

const MISSING = "–";

export function number(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined) return MISSING;
  return value.toLocaleString("en", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function percent(value: number | null | undefined, digits = 1): string {
  return value === null || value === undefined ? MISSING : `${number(value * 100, digits)}%`;
}

export function clock(seconds: number): string {
  const whole = Math.floor(seconds);
  const parts = [Math.floor(whole / 3600), Math.floor(whole / 60) % 60, whole % 60];
  return (parts[0] ? parts : parts.slice(1)).map((p) => String(p).padStart(2, "0")).join(":");
}

export const EVENT_NAMES: Record<string, string> = {
  bs_failure: "Station failure",
  bs_degradation: "Equipment degradation",
  backhaul_degradation: "Backhaul degradation",
  interference: "External interference",
  traffic_scale: "Traffic change",
  bs_sleep: "Scheduled sleep",
};

const LOG_NAMES: Record<string, string> = {
  bs_failed: "Station failed",
  overload_trip: "Station shut down by overload",
  bs_restored: "Station restored",
  bs_sleeping: "Station asleep",
  bs_waking: "Station waking up",
  bs_active: "Station active",
  tx_power_set: "Transmit power set",
  cell_offset_set: "Handover bias set",
  backhaul_relayed: "Backhaul carried by",
};

export function describeLog(entry: LogEntry): string {
  const event = EVENT_NAMES[entry.detail] ?? entry.detail;
  if (entry.type === "event_started") return `${event} started`;
  if (entry.type === "event_ended") return `${event} ended`;
  const name = LOG_NAMES[entry.type] ?? entry.type.replaceAll("_", " ");
  return entry.detail && !(entry.detail in EVENT_NAMES) ? `${name}: ${entry.detail}` : name;
}

export const CONTROLLER_NAMES: Record<string, string> = {
  none: "No controller",
  reactive: "Reactive self-healing",
  energy: "Energy saving by load alone",
  unified: "Self-healing with digital twin",
  aether6: "Aether6: self-healing and energy",
};

export const INCIDENT_NAMES: Record<string, string> = {
  outage: "Station outage",
  backhaul_fault: "Backhaul fault",
  equipment_fault: "Equipment fault",
  congestion: "Congestion",
};

export function describeAction(action: Pick<WhatIfAction, "kind" | "value">): string {
  switch (action.kind) {
    case "set_tx_power":
      return `Set transmit power to ${action.value} dBm`;
    case "set_cell_offset":
      return `Set handover bias to ${action.value} dB`;
    case "relay_backhaul":
      return action.value ? `Send traffic through ${action.value}` : "Return to its own backhaul";
    case "wake":
      return "Wake up";
    case "sleep":
      return "Put to sleep";
    default:
      return action.kind.replaceAll("_", " ");
  }
}

/** Events that have started and not ended, matched by kind and target. */
export function activeEvents(events: LogEntry[]): LogEntry[] {
  const open: LogEntry[] = [];
  for (const entry of events) {
    if (entry.type === "event_started") open.push(entry);
    if (entry.type === "event_ended") {
      const index = open.findIndex((e) => e.detail === entry.detail && e.target === entry.target);
      if (index >= 0) open.splice(index, 1);
    }
  }
  return open;
}
