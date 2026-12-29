import { useState } from "react";
import { api } from "../services/api";
import { clock, describeAction, number, percent } from "../services/format";
import { attempt } from "../stores/network";
import type { Savings } from "../types/api";
import { Button, Panel } from "./ui";

/** What could be switched down now. Only looks; the controller or the user acts. */
export function SavingsPanel() {
  const [result, setResult] = useState<{ savings: Savings | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const look = async () => {
    setBusy(true);
    await attempt(async () => setResult({ savings: await api.savings() }));
    setBusy(false);
  };
  const savings = result?.savings;
  return (
    <Panel
      title="What could be saved now"
      aside={
        <Button disabled={busy} onClick={() => void look()}>
          {busy ? "Checking…" : "Check"}
        </Button>
      }
    >
      <p className="text-muted">
        Tries the least busy stations in the digital twin. An option passes only if service stays
        within limits, also if another station failed afterwards.
      </p>
      {result && !savings && <p className="mt-2">The digital twin needs a few more seconds.</p>}
      {savings && savings.options.length === 0 && <p className="mt-2">There is nothing to try.</p>}
      {savings && savings.options.length > 0 && (
        <div className="mt-3 overflow-x-auto">
          <table className="num w-full min-w-[640px]">
            <caption className="mb-1 text-left text-xs text-muted">
              Predicted from the state at {clock(savings.time_s)}
            </caption>
            <thead>
              <tr className="border-b border-line text-left text-xs text-muted">
                <th className="py-1 pr-4 font-normal">Option</th>
                <th className="py-1 pr-4 text-right font-normal">Saves</th>
                <th className="py-1 pr-4 text-right font-normal">Busiest station</th>
                <th className="py-1 font-normal">Result</th>
              </tr>
            </thead>
            <tbody>
              {savings.options.map((o) => (
                <tr key={o.name} className="border-b border-line last:border-0">
                  <td className="py-1 pr-4">
                    {o.actions.map((a) => `${a.station}: ${describeAction(a)}`).join("; ")}
                  </td>
                  <td className="py-1 pr-4 text-right">{number(o.saved_w)} W</td>
                  <td className="py-1 pr-4 text-right">{percent(o.peak_load, 0)}</td>
                  <td className="py-1">
                    {o.problem
                      ? `Ruled out: ${o.problem}`
                      : o.failure_loss === null
                        ? "Within limits now; a failure was not tried"
                        : "Safe, also if another station failed"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
