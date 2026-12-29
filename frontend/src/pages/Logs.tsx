import { useEffect, useState } from "react";
import { EventList } from "../components/EventList";
import { PageTitle, Panel } from "../components/ui";
import { api } from "../services/api";
import { clock, CONTROLLER_NAMES, number, percent } from "../services/format";
import { attempt, useNetwork } from "../stores/network";
import type { StoredRun } from "../types/api";

export default function Logs() {
  const events = useNetwork((s) => s.events);
  const status = useNetwork((s) => s.simulation?.status);
  const runId = useNetwork((s) => s.simulation?.run_id);
  const [runs, setRuns] = useState<StoredRun[]>([]);
  useEffect(() => {
    void attempt(async () => setRuns(await api.runs()));
  }, [status, runId]);
  return (
    <>
      <PageTitle>Logs and runs</PageTitle>
      <div className="grid items-start gap-4 xl:grid-cols-[24rem_minmax(0,1fr)]">
        <Panel title="Events of this run">
          <EventList events={[...events].reverse()} empty="No events yet." />
        </Panel>
        <Panel title="Stored runs">
          <div className="overflow-x-auto">
            <table className="num w-full text-right">
              <thead className="text-xs text-muted">
                <tr>
                  {["Scenario", "Controller", "Seed", "Status", "Simulated", "Availability", "Quality met", "Throughput", "Loss", "Power"].map(
                    (h, i) => (
                      <th key={h} className={`py-1 pr-3 font-normal ${i === 0 ? "text-left" : ""}`}>
                        {h}
                      </th>
                    ),
                  )}
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.id} className="border-t border-line">
                    <td className="py-1.5 pr-3 text-left">
                      {r.name}
                      {r.manual_actions > 0 && (
                        <span
                          className="text-muted"
                          title="Its configuration alone does not reproduce this run"
                        >
                          {" "}
                          (steered by hand)
                        </span>
                      )}
                    </td>
                    <td className="pr-3 whitespace-nowrap">
                      {CONTROLLER_NAMES[r.controller] ?? r.controller}
                    </td>
                    <td className="pr-3">{r.seed}</td>
                    <td className="pr-3">{r.status}</td>
                    <td className="pr-3">{clock(r.simulated_s)}</td>
                    <td className="pr-3">{percent(r.summary?.availability, 2)}</td>
                    <td className="pr-3">{percent(r.summary?.qos_satisfied_ratio, 2)}</td>
                    <td className="pr-3 whitespace-nowrap">
                      {number(r.summary?.throughput_mbps)} Mbit/s
                    </td>
                    <td className="pr-3">{percent(r.summary?.packet_loss_ratio, 2)}</td>
                    <td className="pr-3 whitespace-nowrap">{number(r.summary?.mean_power_w)} W</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      </div>
    </>
  );
}
