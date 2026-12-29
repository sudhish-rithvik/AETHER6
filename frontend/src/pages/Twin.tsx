import { useMemo, useState } from "react";
import { FailureEffects } from "../components/FailureEffects";
import { Button, Field, inputClass, PageTitle, Panel, StateBadge, Tile } from "../components/ui";
import { api } from "../services/api";
import { clock, describeAction, number, percent } from "../services/format";
import { attempt, useNetwork } from "../stores/network";
import type { Evaluation, WhatIfAction } from "../types/api";
import { TimeSeries } from "../visualization/TimeSeries";

const KINDS: Record<string, { label: string; start: (stations: string[]) => number | string | null }> = {
  sleep: { label: "Put to sleep", start: () => null },
  wake: { label: "Wake up", start: () => null },
  set_tx_power: { label: "Set transmit power (dBm)", start: () => 40 },
  set_cell_offset: { label: "Set handover bias (dB)", start: () => -4 },
  relay_backhaul: { label: "Send traffic through", start: (stations) => stations[0] ?? null },
};
const MAX_OPTIONS = 6;

// label, metric, factor, unit, digits, whether more is better (null: neither)
const COLUMNS: [string, string, number, string, number, boolean | null][] = [
  ["Quality targets met", "qos_satisfied_ratio", 100, "%", 1, true],
  ["Critical devices served", "critical_availability", 100, "%", 1, true],
  ["Throughput", "throughput_mbps", 1, "Mbit/s", 0, true],
  ["Latency", "latency_mean_ms", 1, "ms", 1, false],
  ["Packet loss", "packet_loss_ratio", 100, "%", 2, false],
  ["Power", "power_w", 1, "W", 0, false],
  ["Handovers", "handovers", 1, "", 0, null],
  ["Busiest station", "peak_load", 100, "%", 0, false],
];

function signed(value: number, digits: number): string {
  const text = number(Math.abs(value), digits);
  if (Number(text.replaceAll(",", "")) === 0) return "±0";
  return `${value > 0 ? "+" : "−"}${text}`;
}

function OptionEditor({
  actions,
  stations,
  onChange,
  onRemove,
}: {
  actions: WhatIfAction[];
  stations: string[];
  onChange: (actions: WhatIfAction[]) => void;
  onRemove: () => void;
}) {
  const edit = (index: number, change: Partial<WhatIfAction>) =>
    onChange(actions.map((a, i) => (i === index ? { ...a, ...change } : a)));
  return (
    <fieldset className="min-w-0 rounded border border-line p-3">
      <legend className="sr-only">Option</legend>
      {actions.map((action, i) => (
        <div key={i} className="mb-2 grid grid-cols-1 gap-2 sm:grid-cols-3">
          <Field label="Station">
            <select
              className={inputClass}
              value={action.station}
              onChange={(e) => edit(i, { station: e.target.value })}
            >
              {stations.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </Field>
          <Field label="Action">
            <select
              className={inputClass}
              value={action.kind}
              onChange={(e) =>
                edit(i, {
                  kind: e.target.value,
                  value:
                    KINDS[e.target.value]?.start(stations.filter((s) => s !== action.station)) ?? null,
                })
              }
            >
              {Object.entries(KINDS).map(([kind, { label }]) => (
                <option key={kind} value={kind}>
                  {label}
                </option>
              ))}
            </select>
          </Field>
          {typeof action.value === "number" && (
            <Field label="Value">
              <input
                type="number"
                className={inputClass}
                value={action.value}
                onChange={(e) => edit(i, { value: e.target.valueAsNumber || 0 })}
              />
            </Field>
          )}
          {action.kind === "relay_backhaul" && (
            <Field label="Through">
              <select
                className={inputClass}
                value={String(action.value)}
                onChange={(e) => edit(i, { value: e.target.value })}
              >
                {stations
                  .filter((s) => s !== action.station)
                  .map((s) => (
                    <option key={s}>{s}</option>
                  ))}
              </select>
            </Field>
          )}
        </div>
      ))}
      <div className="flex gap-3 text-xs">
        <button
          type="button"
          className="underline"
          onClick={() => onChange([...actions, { kind: "wake", station: stations[0] ?? "", value: null }])}
        >
          Combine with another action
        </button>
        <button type="button" className="underline" onClick={onRemove}>
          Remove option
        </button>
      </div>
    </fieldset>
  );
}

function Result({ result }: { result: Evaluation }) {
  const [reference] = result.options;
  const failures = Object.entries(result.assumed_failures);
  return (
    <Panel title="Predicted outcomes">
      <p className="mb-3 text-muted">
        Average over the {number(result.horizon_s)} s after {clock(result.time_s)}
        {failures.map(([s, t]) => `, assuming that ${s} fails after ${number(t)} s`)}. Below each value:
        the change from no action, and its range over {result.futures} possible futures.
        {result.degraded && " The twin was out of step at that time, so trust this less."}
      </p>
      <div className="overflow-x-auto">
        <table className="num w-full text-right">
          <thead className="text-xs text-muted">
            <tr>
              <th className="py-1 pr-3 text-left font-normal">Option</th>
              {COLUMNS.map(([label, , , unit]) => (
                <th key={label} className="py-1 pr-3 font-normal">
                  {label} {unit && `(${unit})`}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.options.map((option, n) => (
              <tr key={n} className="border-t border-line align-top">
                <th className="max-w-56 py-2 pr-3 text-left font-medium">{option.name}</th>
                {COLUMNS.map(([label, key, factor, , digits, up]) => {
                  const mean = option.metrics[key];
                  const change = option.change[key];
                  const [m, low, high] = [change?.mean, change?.low, change?.high].map((v) =>
                    v === null || v === undefined ? null : v * factor,
                  );
                  // Better or worse only if every possible future agrees
                  const clear = low != null && high != null && (low > 0 || high < 0);
                  const good = clear && up !== null && low > 0 === up;
                  return (
                    <td key={label} className="py-2 pr-3">
                      {number(mean == null ? null : mean * factor, digits)}
                      {option !== reference && m != null && low != null && high != null && (
                        <span className="block text-xs whitespace-nowrap text-muted">
                          {signed(m, digits)}
                          {clear && up !== null && signed(m, digits) !== "±0" && (
                            <span className="text-ink"> {good ? "better" : "worse"}</span>
                          )}
                          <span className="block">
                            {signed(low, digits)} to {signed(high, digits)}
                          </span>
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h3 className="mt-4 mb-1 font-medium">Predicted load of each station</h3>
      <div className="overflow-x-auto">
        <table className="num w-full text-right">
          <thead className="text-xs text-muted">
            <tr>
              <th className="py-1 pr-3 text-left font-normal">Option</th>
              {result.base_station_ids.map((id) => (
                <th key={id} className="py-1 pr-3 font-normal">
                  {id}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.options.map((option, n) => (
              <tr key={n} className="border-t border-line">
                <th className="max-w-56 py-1.5 pr-3 text-left font-medium">{option.name}</th>
                {option.station_load.map((load, i) => (
                  <td key={i} className="py-1.5 pr-3">
                    {percent(load, 0)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function WhatIf({ stations, onResult }: { stations: string[]; onResult: (r: Evaluation) => void }) {
  const [options, setOptions] = useState<WhatIfAction[][]>(() => [
    [{ kind: "sleep", station: stations[0] ?? "", value: null }],
  ]);
  const [horizon, setHorizon] = useState(30);
  const [failing, setFailing] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    await attempt(async () =>
      onResult(
        await api.evaluate({
          options: options.map((actions) => ({
            name: actions
              .map((a) => `${a.station}: ${describeAction(a)}`)
              .join(", ")
              .slice(0, 60),
            actions,
          })),
          horizon_s: horizon,
          assumed_failures: failing ? { [failing]: 5 } : {},
        }),
      ),
    );
    setBusy(false);
  };
  return (
    <Panel title="What if">
      <p className="mb-3 text-muted">
        Nothing is carried out. Every option is compared with no action in the same possible futures.
      </p>
      <div className="grid gap-3">
        {options.map((actions, i) => (
          <OptionEditor
            key={i}
            actions={actions}
            stations={stations}
            onChange={(changed) => setOptions(options.map((o, k) => (k === i ? changed : o)))}
            onRemove={() => setOptions(options.filter((_, k) => k !== i))}
          />
        ))}
        <div>
          <Button
            disabled={options.length >= MAX_OPTIONS}
            onClick={() =>
              setOptions([...options, [{ kind: "sleep", station: stations[0] ?? "", value: null }]])
            }
          >
            Add option
          </Button>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="Look ahead">
            <select
              className={inputClass}
              value={horizon}
              onChange={(e) => setHorizon(Number(e.target.value))}
            >
              {[10, 30, 60, 120].map((s) => (
                <option key={s} value={s}>
                  {s} s
                </option>
              ))}
            </select>
          </Field>
          <Field label="Assume a failure in 5 s">
            <select
              className={inputClass}
              value={failing}
              onChange={(e) => setFailing(e.target.value)}
            >
              <option value="">None</option>
              {stations.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </Field>
        </div>
        <div>
          <Button primary disabled={busy} onClick={() => void run()}>
            {busy ? "Simulating…" : "Evaluate"}
          </Button>
        </div>
      </div>
    </Panel>
  );
}

export default function Twin() {
  const twin = useNetwork((s) => s.twin);
  const topology = useNetwork((s) => s.topology);
  const stations = topology?.base_stations.map((s) => s.id) ?? [];
  const runId = useNetwork((s) => s.simulation?.run_id);
  const [result, setResult] = useState<{ run: string | undefined; data: Evaluation } | null>(null);
  const rows = useMemo(
    () => (twin?.checks ?? []).map((c) => ({ ...c, timestamp_s: c.time_s })),
    [twin],
  );
  const started = twin !== null && twin.error !== null;
  return (
    <>
      <PageTitle note="A second simulation that follows the network through its telemetry alone and looks ahead.">
        Digital twin
      </PageTitle>
      <div className="grid gap-4">
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <div className="rounded border border-line bg-surface px-3 py-2.5">
            <div className="text-xs text-muted">Agreement with the network</div>
            <div className="mt-1.5">
              {!started ? (
                <StateBadge colour="var(--muted)" symbol="–" label="Not checked yet" />
              ) : twin.degraded ? (
                <StateBadge colour="var(--warning)" symbol="!" label="Out of step" />
              ) : (
                <StateBadge colour="var(--good)" symbol="" label="In step" />
              )}
            </div>
          </div>
          <Tile
            label="Confidence"
            value={started ? percent(twin.confidence, 0) : "–"}
            note="A scale, not a probability"
          />
          <Tile
            label="Error of recent forecasts"
            value={percent(twin?.error, 1)}
            note={twin ? `Out of step above ${percent(twin.max_error, 0)}` : undefined}
          />
          <Tile label="Checks" value={number(twin?.checks.length ?? 0)} note="One every 10 s, fewer at high speed" />
        </div>
        <TimeSeries
          title="Error of the load forecast, 10 s ahead"
          unit="%"
          factor={100}
          rows={rows}
          empty="The first check comes 10 s after the start."
          series={[
            { key: "load_error", name: "Twin", colour: "--series-1" },
            { key: "persistence_load_error", name: "Assuming no change", colour: "--series-2" },
          ]}
        />
        {stations.length > 0 && (
          <WhatIf
            key={stations.join()}
            stations={stations}
            onResult={(data) => setResult({ run: runId, data })}
          />
        )}
        {result && result.run === runId && <Result result={result.data} />}
        {started && <FailureEffects key={runId} />}
      </div>
    </>
  );
}
