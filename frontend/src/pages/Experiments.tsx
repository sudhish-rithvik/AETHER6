import { type FormEvent, useEffect, useState } from "react";
import { Button, Field, inputClass, PageTitle, Panel } from "../components/ui";
import { api } from "../services/api";
import { number } from "../services/format";
import { attempt, useNetwork } from "../stores/network";
import type { Experiment, ExperimentResults, Preset } from "../types/api";
import { Intervals } from "../visualization/Intervals";

const STATUS: Record<Experiment["status"], string> = {
  created: "Not started",
  running: "Running",
  cancelling: "Stopping",
  cancelled: "Stopped",
  interrupted: "Interrupted",
  finished: "Finished",
  failed: "Failed",
};
const RANDOM = "random conditions";
const pretty = (name: string) => name.replaceAll("_", " ");

function Choices({
  legend,
  options,
  chosen,
  onChange,
}: {
  legend: string;
  options: { id: string; label: string; note?: string }[];
  chosen: string[];
  onChange: (ids: string[]) => void;
}) {
  return (
    <fieldset>
      <legend className="mb-1 text-xs text-muted">{legend}</legend>
      <div className="max-h-44 overflow-y-auto rounded border border-line bg-page p-2">
        {options.map((o) => (
          <label key={o.id} className="flex items-center gap-2 py-0.5" title={o.note}>
            <input
              type="checkbox"
              checked={chosen.includes(o.id)}
              onChange={(e) =>
                // Keeps the order of the list, whatever the order of the clicks
                onChange(
                  options
                    .map((x) => x.id)
                    .filter((id) => (id === o.id ? e.target.checked : chosen.includes(id))),
                )
              }
            />
            {o.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function Planner({ onCreated }: { onCreated: (id: number) => void }) {
  const [presets, setPresets] = useState<Preset[]>([]);
  const [controllers, setControllers] = useState<{ id: string; label: string }[]>([]);
  const [name, setName] = useState("my_experiment");
  const [cases, setCases] = useState<string[]>([]);
  const [compared, setCompared] = useState(["none", "reactive", "aether6"]);
  const [proposed, setProposed] = useState("aether6");
  const [seeds, setSeeds] = useState(5);
  const [firstSeed, setFirstSeed] = useState(1);
  const [duration, setDuration] = useState("");
  useEffect(() => {
    void attempt(async () => {
      const [p, c] = await Promise.all([api.presets(), api.experimentControllers()]);
      setPresets(p);
      setControllers(c);
    });
  }, []);
  const runs = cases.length * compared.length * seeds;
  const ready = runs > 0 && compared.includes(proposed);

  async function submit(event: FormEvent) {
    event.preventDefault();
    await attempt(async () => {
      const made = await api.createExperiment({
        name,
        question: "",
        controllers: compared,
        proposed,
        first_seed: firstSeed,
        seeds,
        duration_s: duration === "" ? null : Number(duration),
        cases: cases.map((id) =>
          id === RANDOM
            ? { preset: "default", conditions: "random" }
            : { preset: id, conditions: "fixed" },
        ),
      });
      onCreated(made.id);
      await api.experiment(made.id, "start");
    });
  }

  return (
    <Panel title="New experiment">
      <form onSubmit={submit} className="space-y-3">
        <Field label="Name (letters, digits, _ and -)">
          <input
            className={inputClass}
            value={name}
            onChange={(e) => setName(e.target.value)}
            pattern="[A-Za-z0-9_\-]{1,64}"
            required
          />
        </Field>
        <Choices
          legend="Scenarios"
          options={[
            { id: RANDOM, label: "Random faults and demand", note: "Different for every seed" },
            ...presets.map((p) => ({ id: p.id, label: pretty(p.name), note: p.description })),
          ]}
          chosen={cases}
          onChange={setCases}
        />
        <Choices
          legend="Controllers to compare"
          options={controllers}
          chosen={compared}
          onChange={setCompared}
        />
        <Field label="Compare the others with">
          <select
            className={inputClass}
            value={proposed}
            onChange={(e) => setProposed(e.target.value)}
          >
            {controllers
              .filter((c) => compared.includes(c.id) || c.id === proposed)
              .map((c) => (
                <option key={c.id} value={c.id}>
                  {c.label}
                </option>
              ))}
          </select>
        </Field>
        <div className="grid grid-cols-3 gap-2">
          <Field label="Seeds">
            <input
              type="number"
              min={1}
              max={200}
              required
              className={inputClass}
              value={seeds}
              onChange={(e) => setSeeds(e.target.valueAsNumber || 0)}
            />
          </Field>
          <Field label="First seed">
            <input
              type="number"
              min={0}
              required
              className={inputClass}
              value={firstSeed}
              onChange={(e) => setFirstSeed(e.target.valueAsNumber || 0)}
            />
          </Field>
          <Field label="Duration (s)">
            <input
              type="number"
              min={10}
              placeholder="as is"
              className={inputClass}
              value={duration}
              onChange={(e) => setDuration(e.target.value)}
            />
          </Field>
        </div>
        <Button type="submit" primary disabled={!ready}>
          {ready ? `Start ${runs} runs` : "Start runs"}
        </Button>
        {!ready && <p className="text-xs text-muted">Choose at least one scenario and controller.</p>}
      </form>
    </Panel>
  );
}

function List({
  items,
  selected,
  onSelect,
}: {
  items: Experiment[];
  selected: number | null;
  onSelect: (id: number | null) => void;
}) {
  if (!items.length) return <p className="text-muted">No experiments yet.</p>;
  return (
    <ul>
      {items.map((e) => {
        const busy = e.status === "running" || e.status === "cancelling";
        return (
          <li
            key={e.id}
            className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-line py-2 first:border-t-0"
          >
            <button
              type="button"
              aria-pressed={selected === e.id}
              className={`min-w-0 flex-1 text-left underline-offset-2 hover:underline ${selected === e.id ? "font-medium" : ""}`}
              onClick={() => onSelect(e.id)}
            >
              {e.name} <span className="text-muted">#{e.id}</span>
            </button>
            <span className="num text-muted">
              {STATUS[e.status]}, {e.finished} of {e.total} runs
            </span>
            <progress
              className="h-1.5 w-24"
              value={e.finished}
              max={e.total}
              aria-label={`Progress of ${e.name}`}
            />
            {e.status === "running" && (
              <Button onClick={() => attempt(() => api.experiment(e.id, "cancel"))}>Stop</Button>
            )}
            {!busy && e.status !== "finished" && (
              <Button onClick={() => attempt(() => api.experiment(e.id, "start"))}>
                {e.finished ? "Continue" : "Start"}
              </Button>
            )}
            {!busy && (
              <Button
                aria-label={`Delete ${e.name} #${e.id}`}
                onClick={() => {
                  if (!confirm(`Delete “${e.name}” and its ${e.finished} runs?`)) return;
                  if (selected === e.id) onSelect(null);
                  void attempt(() => api.deleteExperiment(e.id));
                }}
              >
                Delete
              </Button>
            )}
            {e.error && <span className="w-full text-critical">{e.error}</span>}
          </li>
        );
      })}
    </ul>
  );
}

const DIGITS: Record<string, number> = { "%": 2, W: 0, ms: 0, "Mbit/s": 0 };

function Results({ experiment }: { experiment: Experiment }) {
  const [data, setData] = useState<ExperimentResults | null>(null);
  const [metric, setMetric] = useState("quality");
  const { id, finished } = experiment;
  useEffect(() => {
    if (!finished) return;
    let current = true;
    api
      .experimentResults(id)
      .then((result) => current && setData(result))
      .catch(() => {}); // deleted in the meantime; the list shows it
    return () => {
      current = false;
    };
  }, [id, finished]);
  if (!finished || !data) {
    return <Panel title={experiment.name}>Results appear with the first finished runs.</Panel>;
  }
  const { label, unit, better } = data.metrics[metric]!;
  const digits = DIGITS[unit] ?? 1;
  const name = (c: string) => data.labels[c] ?? c;
  const difference = unit === "%" ? "points" : unit;
  return (
    <Panel
      title={`Results of ${experiment.name}`}
      aside={
        <a
          className="rounded border border-line bg-raised px-3 py-1.5 font-medium hover:border-muted"
          href={`/api/experiments/${id}/export`}
          download
        >
          Export as ZIP
        </a>
      }
    >
      <div className="mb-4 flex flex-wrap items-end gap-4">
        <div className="w-72">
          <Field label="Metric">
            <select className={inputClass} value={metric} onChange={(e) => setMetric(e.target.value)}>
              {Object.entries(data.metrics).map(([key, m]) => (
                <option key={key} value={key}>
                  {m.label}, {m.unit}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <p className="flex-1 text-xs text-muted">
          Simulated data. {better > 0 ? "More" : "Less"} is better. Differences are{" "}
          {name(data.proposed)} minus the other controller on the same seeds, with 95% confidence
          intervals. “Clearly” means p &lt; 0.05 after Holm’s correction.
        </p>
      </div>
      {Object.entries(data.cases).map(([key, entry]) => {
        const m = entry.metrics[metric]!;
        const rows = Object.entries(m.proposed_minus).map(([c, d]) => ({
          label: `vs ${name(c)}`,
          difference: d,
        }));
        return (
          <section key={key} aria-label={pretty(key)} className="mb-6">
            <h3 className="mb-1 font-medium">
              {pretty(key)}{" "}
              <span className="font-normal text-muted">
                ({entry.seeds.length} of {experiment.seeds} seeds complete)
              </span>
            </h3>
            <table className="num mb-2 text-right">
              <thead className="text-xs text-muted">
                <tr>
                  <th className="py-1 pr-6 text-left font-normal">Controller</th>
                  <th className="pr-6 font-normal">
                    {label}, {unit}
                  </th>
                  <th className="font-normal">Standard deviation</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(m.controllers).map(([c, v]) => (
                  <tr key={c} className="border-t border-line">
                    <td className={`py-1 pr-6 text-left ${c === data.proposed ? "font-medium" : ""}`}>
                      {name(c)}
                    </td>
                    <td className="pr-6">{number(v.mean, digits)}</td>
                    <td>{number(v.sd, digits)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {rows.length > 0 ? (
              <Intervals rows={rows} better={better} unit={difference} digits={digits} />
            ) : (
              <p className="text-xs text-muted">
                Differences need at least two seeds that every controller has finished.
              </p>
            )}
          </section>
        );
      })}
    </Panel>
  );
}

export default function Experiments() {
  const items = useNetwork((s) => s.experiments);
  const [selected, setSelected] = useState<number | null>(null);
  const shown = items.find((e) => e.id === selected) ?? items[0];
  return (
    <>
      <PageTitle note="Compare controllers over many simulated runs under identical conditions. They run in the background, apart from the live network.">
        Experiments
      </PageTitle>
      <div className="grid items-start gap-4 xl:grid-cols-[22rem_minmax(0,1fr)]">
        <Planner onCreated={setSelected} />
        <div className="grid min-w-0 gap-4">
          <Panel title="Experiments">
            <List items={items} selected={shown?.id ?? null} onSelect={setSelected} />
          </Panel>
          {shown && <Results key={shown.id} experiment={shown} />}
        </div>
      </div>
    </>
  );
}
