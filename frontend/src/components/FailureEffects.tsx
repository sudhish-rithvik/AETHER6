import { useState } from "react";
import { api } from "../services/api";
import { clock, percent } from "../services/format";
import { attempt } from "../stores/network";
import type { Dependencies } from "../types/api";
import { Button, Panel } from "./ui";

/** Quick estimate for every station at once; the what-if above simulates a single case. */
export function FailureEffects() {
  const [graph, setGraph] = useState<Dependencies | null>(null);
  const load = () =>
    attempt(async () => {
      setGraph(await api.dependencies());
    });
  return (
    <Panel
      title="If a station failed"
      aside={<Button onClick={() => void load()}>{graph ? "Update" : "Estimate"}</Button>}
    >
      <p className="mb-3 text-muted">
        A rough estimate of who would take over the devices, and whether overload would then spread.
        Use the what-if above to simulate one case properly.
      </p>
      {graph && (
        <div className="overflow-x-auto">
          <table className="num w-full min-w-[560px]">
            <caption className="mb-1 text-left text-xs text-muted">
              State at {clock(graph.time_s)}. Overload counts from{" "}
              {percent(graph.overload_limit, 0)}.
            </caption>
            <thead>
              <tr className="border-b border-line text-left text-xs text-muted">
                <th className="py-1 pr-4 font-normal">Failing station</th>
                <th className="py-1 pr-4 text-right font-normal">Its load now</th>
                <th className="py-1 pr-4 font-normal">Takes over most</th>
                <th className="py-1 font-normal">Overload would spread to</th>
              </tr>
            </thead>
            <tbody>
              {graph.chains.map((c) => {
                const from = graph.base_station_ids.indexOf(c.station);
                const spill = graph.spill[from] ?? [];
                const heir = spill.indexOf(Math.max(...spill));
                return (
                  <tr key={c.station} className="border-b border-line last:border-0">
                    <td className="py-1 pr-4 font-semibold">{c.station}</td>
                    <td className="py-1 pr-4 text-right">{percent(graph.load[from], 0)}</td>
                    <td className="py-1 pr-4">
                      {(spill[heir] ?? 0) > 0
                        ? `${graph.base_station_ids[heir]}: ${percent(graph.load[heir], 0)} → ${percent(c.load_after[heir], 0)}`
                        : "Nobody"}
                    </td>
                    <td className="py-1">{c.followers.join(", then ") || "None"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
