import { useState } from "react";
import { api } from "../services/api";
import { attempt, useNetwork } from "../stores/network";
import type { SimulationEvent, TopologyStation } from "../types/api";
import { Button, Field, inputClass, Panel } from "./ui";

const KINDS = {
  bs_failure: "Fail the station",
  bs_degradation: "Degrade it until it fails (60 s)",
  backhaul_degradation: "Cut its backhaul to 2%",
  traffic_scale: "Raise demand around it eightfold",
  interference: "Add an interferer next to it",
} as const;

function build(kind: keyof typeof KINDS, site: TopologyStation, duration: number): SimulationEvent {
  const base = { type: kind, time_s: 0, duration_s: duration };
  const here = { x_m: site.x_m, y_m: site.y_m };
  switch (kind) {
    case "bs_failure":
      return { ...base, target: site.id };
    case "bs_degradation":
      return { ...base, target: site.id, time_to_failure_s: 60 };
    case "backhaul_degradation":
      return { ...base, target: site.id, capacity_factor: 0.02 };
    case "traffic_scale":
      return { ...base, factor: 8, center: here, radius_m: 200 };
    case "interference":
      return { ...base, position: { ...here, x_m: here.x_m + 100 }, power_dbm: 50 };
  }
}

export function InjectPanel({ stationId }: { stationId: string }) {
  const site = useNetwork((s) => s.topology?.base_stations.find((b) => b.id === stationId));
  const status = useNetwork((s) => s.simulation?.status);
  const [kind, setKind] = useState<keyof typeof KINDS>("bs_failure");
  const [duration, setDuration] = useState(120);
  const usable = status === "ready" || status === "running" || status === "paused";
  return (
    <Panel title={`Inject a fault at ${stationId}`}>
      <div className="grid gap-3">
        <Field label="Fault">
          <select
            className={inputClass}
            value={kind}
            onChange={(e) => setKind(e.target.value as keyof typeof KINDS)}
          >
            {Object.entries(KINDS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Ends after (simulated seconds)">
          <input
            className={inputClass}
            type="number"
            min={1}
            value={duration}
            onChange={(e) => setDuration(e.target.valueAsNumber)}
          />
        </Field>
        <Button
          disabled={!site || !usable || !(duration > 0)}
          onClick={() => site && attempt(() => api.inject(build(kind, site, duration)))}
        >
          Inject now
        </Button>
      </div>
    </Panel>
  );
}
