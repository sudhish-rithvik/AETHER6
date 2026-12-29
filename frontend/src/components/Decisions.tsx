import { api } from "../services/api";
import { clock, describeAction, number } from "../services/format";
import { attempt, useNetwork } from "../stores/network";
import type { Decision } from "../types/api";
import { Button, Panel } from "./ui";

const SHOWN = 100;
const RISKS: Record<string, string> = {
  disruption: "service lost in bad futures",
  cascade: "more stations overloaded",
  coverage_loss: "devices without a cell",
  uncertainty: "futures disagree",
  twin_error: "error of the twin",
  reversal: "extra handovers",
};
const STATUS: Record<Decision["status"], string> = {
  "no action": "No action",
  executed: "Executed",
  proposed: "Waiting for approval",
  expired: "Not approved in time",
  "rolled back": "Rolled back",
};

const points = (value: number) => {
  const rounded = Math.round(value * 10) / 10;
  return `${rounded < 0 ? "−" : "+"}${number(Math.abs(rounded), 1)}`;
};

function mainRisk(parts: Record<string, number>): string {
  const [name, value] = Object.entries(parts).reduce((a, b) => (b[1] > a[1] ? b : a));
  return value >= 0.05 ? (RISKS[name] ?? name) : "–";
}

function Options({ decision }: { decision: Decision }) {
  return (
    <details className="mt-2">
      <summary className="cursor-pointer text-accent">
        {decision.options.length} options compared
      </summary>
      <div className="mt-2 overflow-x-auto">
        <table className="num w-full min-w-[640px]">
          <thead>
            <tr className="border-b border-line text-left text-xs text-muted">
              <th className="py-1 pr-3 font-normal">Option</th>
              {["Benefit", "Energy", "Cost", "Risk", "Total"].map((h) => (
                <th key={h} className="py-1 pr-3 text-right font-normal">
                  {h}
                </th>
              ))}
              <th className="py-1 font-normal">Main risk, or why it is ruled out</th>
            </tr>
          </thead>
          <tbody>
            {decision.options.map((o) => (
              <tr key={o.name} className="border-b border-line align-top last:border-0">
                <td className={`py-1 pr-3 ${o.name === decision.chosen ? "font-semibold" : ""}`}>
                  {o.name}
                </td>
                <td className="py-1 pr-3 text-right">{points(o.benefit)}</td>
                <td className="py-1 pr-3 text-right">{points(o.energy)}</td>
                <td className="py-1 pr-3 text-right">{number(o.cost, 1)}</td>
                <td className="py-1 pr-3 text-right">{number(o.risk, 1)}</td>
                <td className="py-1 pr-3 text-right font-semibold">{points(o.utility)}</td>
                <td className="py-1">{o.violation ?? mainRisk(o.parts)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

async function setMode(autonomous: boolean) {
  useNetwork.setState({ autonomous }); // the switch moves at once
  if (!(await attempt(() => api.healingMode(autonomous)))) {
    useNetwork.setState({ autonomous: !autonomous });
  }
}

export function Decisions() {
  const decisions = useNetwork((s) => s.decisions);
  const autonomous = useNetwork((s) => s.autonomous);
  const status = useNetwork((s) => s.simulation?.status);
  const active = status === "running" || status === "paused";
  const newestExecuted = decisions.findLast((d) => d.status === "executed")?.id;
  const verdicts = decisions.flatMap((d) => (d.verification ? [d.verification.verdict] : []));
  const judged = verdicts.filter((v) => v !== "inconclusive");
  const worked = judged.filter((v) => v === "confirmed").length;
  const undone = decisions.filter((d) => d.status === "rolled back").length;
  return (
    <div className="mb-4">
    <Panel title="Decisions">
      <div className="mb-3 flex flex-wrap items-center gap-x-6 gap-y-3">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={autonomous}
            onChange={(e) => void setMode(e.target.checked)}
          />
          Act without asking
        </label>
        <Button disabled={!active} onClick={() => void attempt(api.plan)}>
          Weigh options now
        </Button>
        <span className="text-muted">
          {judged.length
            ? `${worked} of ${judged.length} judged actions had the promised effect; ${undone} rolled back`
            : "No action has been judged yet"}
        </span>
      </div>
      <p className="mb-2 text-xs text-muted">
        In points: one point is 1% of all devices with their quality target met. Predicted values
        come from the digital twin, observed ones from the simulated network.
      </p>
      {decisions.length === 0 ? (
        <p className="text-muted">Nothing has called for a decision.</p>
      ) : (
        <ul className="max-h-[36rem] divide-y divide-line overflow-y-auto">
          {decisions
            .slice(-SHOWN)
            .reverse()
            .map((d) => (
              <li key={d.id} className="py-3">
                <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
                  <span className="num text-muted">{clock(d.time_s)}</span>
                  <span className="min-w-48 flex-1">{d.trigger}</span>
                  <span className={d.status === "no action" ? "text-muted" : "font-semibold"}>
                    {STATUS[d.status]}
                  </span>
                  {d.status === "proposed" && (
                    <Button
                      disabled={!active}
                      onClick={() => void attempt(() => api.decide("execute", d.id))}
                    >
                      Approve
                    </Button>
                  )}
                  {d.id === newestExecuted && (
                    <Button
                      disabled={!active}
                      onClick={() => void attempt(() => api.decide("rollback", d.id))}
                    >
                      Undo
                    </Button>
                  )}
                </div>
                {d.actions.length > 0 && (
                  <p>{d.actions.map((a) => `${a.station}: ${describeAction(a)}`).join("; ")}</p>
                )}
                <p className="text-xs text-muted">{d.explanation}</p>
                {d.verification && (
                  <p className="text-xs">
                    Service level against no action: {points(d.verification.expected)} predicted,{" "}
                    {points(d.verification.observed)} observed ({d.verification.verdict})
                  </p>
                )}
                {d.options.length > 0 && <Options decision={d} />}
              </li>
            ))}
        </ul>
      )}
    </Panel>
    </div>
  );
}
