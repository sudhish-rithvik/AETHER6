import { Link } from "react-router";
import { PageTitle, Panel, StateBadge, Tile } from "../components/ui";
import { clock, CONTROLLER_NAMES, describeAction, INCIDENT_NAMES, number } from "../services/format";
import { Decisions } from "../components/Decisions";
import { useNetwork } from "../stores/network";

const SHOWN = 200;

export default function Healing() {
  const incidents = useNetwork((s) => s.incidents);
  const actions = useNetwork((s) => s.actions);
  const controller = useNetwork((s) => s.simulation?.controller ?? "none");
  const planned = controller === "unified" || controller === "aether6";
  const open = incidents.filter((i) => i.closed_s === null);
  const refused = actions.filter((a) => a.outcome !== "applied").length;
  if (controller === "none") {
    return (
      <>
        <PageTitle>Self-healing</PageTitle>
        <Panel title="No controller is running">
          <p>
            Devices still look for a new cell by themselves, but nothing else reacts to faults.
            Choose a controller on the{" "}
            <Link to="/scenarios" className="text-accent underline">
              Scenarios
            </Link>{" "}
            page and run a scenario.
          </p>
        </Panel>
      </>
    );
  }
  return (
    <>
      <PageTitle
        note={
          planned
            ? "Tries its options in the digital twin, weighs benefit against risk, and checks afterwards whether the network really improved."
            : "Reacts to fixed thresholds on telemetry. It does not predict, and it does not check an action before taking it."
        }
      >
        Self-healing
      </PageTitle>
      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile label="Controller" value={CONTROLLER_NAMES[controller] ?? controller} />
        <Tile label="Open incidents" value={number(open.length)} />
        <Tile label="Incidents so far" value={number(incidents.length)} />
        <Tile
          label="Actions so far"
          value={number(actions.length)}
          note={refused ? `${refused} refused by the network` : undefined}
        />
      </div>
      {planned && <Decisions />}
      <div className="grid items-start gap-4 xl:grid-cols-2">
        <Panel title="Incidents">
          {incidents.length === 0 ? (
            <p className="text-muted">Nothing noticed so far.</p>
          ) : (
            <ul className="divide-y divide-line">
              {incidents
                .slice(-SHOWN)
                .reverse()
                .map((i) => (
                  <li key={i.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2">
                    <span className="num w-7 text-muted">#{i.id}</span>
                    <span className="min-w-40 flex-1">
                      {INCIDENT_NAMES[i.kind] ?? i.kind} at {i.station}
                      <span className="block text-xs text-muted">{i.evidence}</span>
                    </span>
                    <span className="num text-muted">
                      {clock(i.opened_s)} – {i.closed_s === null ? "now" : clock(i.closed_s)}
                    </span>
                    <span className="w-20">
                      {i.closed_s === null ? (
                        <StateBadge colour="var(--critical)" symbol="!" label="Open" />
                      ) : (
                        <StateBadge colour="var(--good)" symbol="✓" label="Closed" />
                      )}
                    </span>
                  </li>
                ))}
            </ul>
          )}
        </Panel>
        <Panel title="Controller actions">
          {actions.length === 0 ? (
            <p className="text-muted">No action has been necessary.</p>
          ) : (
            <ul className="divide-y divide-line">
              {actions
                .slice(-SHOWN)
                .reverse()
                .map((a, index) => (
                  <li key={actions.length - index} className="flex flex-wrap gap-x-4 gap-y-1 py-2">
                    <span className="num w-12 text-muted">{clock(a.time_s)}</span>
                    <span className="min-w-40 flex-1">
                      {a.station}: {describeAction(a)}
                      <span className="block text-xs text-muted">
                        {a.reason}
                        {a.incident !== null && ` (incident #${a.incident})`}
                      </span>
                    </span>
                    {a.outcome !== "applied" && <span className="text-critical">{a.outcome}</span>}
                  </li>
                ))}
            </ul>
          )}
        </Panel>
      </div>
    </>
  );
}
