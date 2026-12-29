import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { Button, Field, inputClass, PageTitle, Panel } from "../components/ui";
import { api } from "../services/api";
import { CONTROLLER_NAMES, EVENT_NAMES } from "../services/format";
import { attempt, useNetwork } from "../stores/network";
import type { Config, Preset, SavedScenario, SimulationEvent } from "../types/api";

const PROFILES = ["3.5GHz", "28GHz", "140GHz-exploratory"];
const EVENT_TEMPLATES: Record<string, SimulationEvent> = {
  bs_failure: { type: "bs_failure", target: "BS-001", time_s: 60, duration_s: 120 },
  bs_degradation: {
    type: "bs_degradation",
    target: "BS-001",
    time_s: 60,
    duration_s: 240,
    time_to_failure_s: 120,
  },
  backhaul_degradation: {
    type: "backhaul_degradation",
    target: "BS-001",
    time_s: 60,
    duration_s: 120,
    capacity_factor: 0.02,
  },
  interference: {
    type: "interference",
    time_s: 60,
    duration_s: 120,
    position: { x_m: 500, y_m: 500 },
    power_dbm: 50,
  },
  traffic_scale: { type: "traffic_scale", time_s: 60, duration_s: 120, factor: 3 },
  bs_sleep: { type: "bs_sleep", target: "BS-001", time_s: 60, duration_s: 120 },
};
// The settings an event offers for editing; anything else it holds is kept as it is
const EVENT_FIELDS: [string, string][] = [
  ["target", "Station"],
  ["time_s", "Start (s)"],
  ["duration_s", "Duration (s)"],
  ["time_to_failure_s", "Fails after (s)"],
  ["capacity_factor", "Capacity factor"],
  ["factor", "Demand factor"],
  ["power_dbm", "Power (dBm)"],
];

function NumberField({
  label,
  value,
  onChange,
  step,
}: {
  label: string;
  value: number;
  onChange: (value: number) => void;
  step?: number;
}) {
  return (
    <Field label={label}>
      <input
        type="number"
        className={inputClass}
        value={Number.isNaN(value) ? "" : value}
        step={step ?? "any"}
        onChange={(e) => onChange(e.target.valueAsNumber)}
      />
    </Field>
  );
}

export default function Scenarios() {
  const [presets, setPresets] = useState<Preset[]>([]);
  const [saved, setSaved] = useState<SavedScenario[]>([]);
  const [config, setConfig] = useState<Config | null>(null);
  const [message, setMessage] = useState("");
  const [controllers, setControllers] = useState<string[]>([]);
  const current = useNetwork((s) => s.simulation?.controller);
  const [picked, setPicked] = useState<string | null>(null);
  const controller = picked ?? current ?? "none";
  const file = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const open = useRef(true);
  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);

  const refresh = async () => setSaved(await api.scenarios());
  useEffect(() => {
    void attempt(async () => {
      const [list, loaded, names] = await Promise.all([
        api.presets(),
        api.config(),
        api.controllers(),
        refresh(),
      ]);
      setPresets(list);
      setConfig(loaded);
      setControllers(names);
    });
  }, []);

  if (!config) return <PageTitle>Scenarios</PageTitle>;
  const edit = (change: Partial<Config>) => {
    setMessage("");
    setConfig({ ...config, ...change });
  };
  const editEvent = (index: number, change: Partial<SimulationEvent>) =>
    edit({
      events: config.events.map((e, i) => (i === index ? ({ ...e, ...change } as SimulationEvent) : e)),
    });

  const run = async () => {
    const started = await attempt(async () => {
      await api.create(config, controller);
      await api.control("start");
    });
    // Whoever has moved on to another page meanwhile stays there
    if (started && open.current) await navigate("/");
  };
  const save = async () => {
    const done = await attempt(async () => {
      await api.saveScenario(config);
      await refresh();
    });
    if (done) setMessage(`Saved “${config.name}”.`);
  };
  const exportFile = () => {
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(config, null, 2)], { type: "application/json" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = `${config.name}.json`;
    link.click();
    URL.revokeObjectURL(url);
  };
  const importFile = async (chosen: File | undefined) => {
    if (!chosen) return;
    const done = await attempt(async () => {
      let content: unknown;
      try {
        content = JSON.parse(await chosen.text());
      } catch {
        throw new Error(`${chosen.name} is not a valid JSON file.`);
      }
      setConfig(await api.validate(content));
    });
    if (done) setMessage(`Imported ${chosen.name}.`);
  };

  return (
    <>
      <PageTitle note="Start from a preset, adjust it, then run it. Running replaces the current simulation.">
        Scenarios
      </PageTitle>
      <div className="grid items-start gap-4 lg:grid-cols-[18rem_minmax(0,1fr)]">
        <div className="grid gap-4">
          {saved.length > 0 && (
            <Panel title="Saved">
              <ul className="grid gap-1">
                {saved.map((s) => (
                  <li key={s.id} className="flex items-center gap-1">
                    <button
                      type="button"
                      className="flex-1 rounded px-2 py-1 text-left hover:bg-raised"
                      onClick={() => edit(s.config)}
                    >
                      {s.name}
                    </button>
                    <button
                      type="button"
                      aria-label={`Delete ${s.name}`}
                      className="rounded px-2 py-1 text-muted hover:bg-raised"
                      onClick={() =>
                        confirm(`Delete the saved scenario “${s.name}”?`) &&
                        attempt(async () => {
                          await api.deleteScenario(s.id);
                          await refresh();
                        })
                      }
                    >
                      ✕
                    </button>
                  </li>
                ))}
              </ul>
            </Panel>
          )}
          <Panel title="Presets">
            <ul className="grid gap-1">
              {presets.map((p) => (
                <li key={p.id}>
                  <button
                    type="button"
                    className={`w-full rounded px-2 py-1.5 text-left hover:bg-raised ${config.name === p.name ? "bg-raised" : ""}`}
                    onClick={() => edit(p.config)}
                  >
                    <span className="block">{p.name.replaceAll("_", " ")}</span>
                    <span className="block text-xs text-muted">{p.description}</span>
                  </button>
                </li>
              ))}
            </ul>
          </Panel>
        </div>
        <div className="grid gap-4">
          <div className="flex flex-wrap items-center gap-2">
            <Button primary onClick={run}>
              Run scenario
            </Button>
            <select
              aria-label="Controller"
              className="rounded border border-line bg-page px-2 py-1.5"
              value={controller}
              onChange={(e) => setPicked(e.target.value)}
            >
              {controllers.map((c) => (
                <option key={c} value={c}>
                  {CONTROLLER_NAMES[c] ?? c}
                </option>
              ))}
            </select>
            <Button onClick={save}>Save</Button>
            <Button onClick={exportFile}>Export</Button>
            <Button onClick={() => file.current?.click()}>Import</Button>
            <input
              ref={file}
              type="file"
              accept="application/json,.json"
              className="hidden"
              aria-label="Import scenario file"
              onChange={(e) => {
                void importFile(e.target.files?.[0]);
                e.target.value = "";
              }}
            />
            <span role="status" className="text-muted">
              {message}
            </span>
          </div>
          <Panel title="General">
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Name (letters, digits, _ and -)">
                <input
                  className={inputClass}
                  value={config.name}
                  onChange={(e) => edit({ name: e.target.value })}
                />
              </Field>
              <NumberField
                label="Duration (s)"
                value={config.duration_s}
                onChange={(duration_s) => edit({ duration_s })}
              />
              <NumberField
                label="Random seed"
                step={1}
                value={config.seed}
                onChange={(seed) => edit({ seed })}
              />
            </div>
          </Panel>
          <Panel title="Network">
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Frequency profile">
                <select
                  className={inputClass}
                  value={config.radio.profile}
                  // Only the profile is sent, so that the server fills in its matching values
                  onChange={(e) =>
                    void attempt(async () =>
                      edit(await api.validate({ ...config, radio: { profile: e.target.value } })),
                    )
                  }
                >
                  {PROFILES.map((p) => (
                    <option key={p}>{p}</option>
                  ))}
                </select>
              </Field>
              <Field label="Macro layout">
                <select
                  className={inputClass}
                  value={config.topology.layout}
                  onChange={(e) =>
                    edit({ topology: { ...config.topology, layout: e.target.value } })
                  }
                >
                  {["hex", "grid", "random", "explicit"].map((l) => (
                    <option key={l} disabled={l === "explicit"}>
                      {l}
                    </option>
                  ))}
                </select>
              </Field>
              <NumberField
                label="Macro spacing (m, hex layout)"
                value={config.topology.inter_site_distance_m}
                onChange={(v) => edit({ topology: { ...config.topology, inter_site_distance_m: v } })}
              />
              <NumberField
                label="Macro cells"
                step={1}
                value={config.topology.num_macro}
                onChange={(v) => edit({ topology: { ...config.topology, num_macro: v } })}
              />
              <NumberField
                label="Small cells"
                step={1}
                value={config.topology.num_small}
                onChange={(v) => edit({ topology: { ...config.topology, num_small: v } })}
              />
              <NumberField
                label="Demand multiplier"
                value={config.traffic.scale}
                onChange={(scale) => edit({ traffic: { ...config.traffic, scale } })}
              />
            </div>
          </Panel>
          <Panel title="Devices">
            <div className="grid gap-3 sm:grid-cols-4">
              {Object.entries(config.devices.classes).map(([key, value]) => (
                <NumberField
                  key={key}
                  label={key.replaceAll("_", " ")}
                  step={1}
                  value={value.count}
                  onChange={(count) =>
                    edit({
                      devices: {
                        ...config.devices,
                        classes: { ...config.devices.classes, [key]: { ...value, count } },
                      },
                    })
                  }
                />
              ))}
            </div>
          </Panel>
          <Panel
            title="Events"
            aside={
              <select
                aria-label="Add an event"
                className="rounded border border-line bg-page px-2 py-1.5"
                value=""
                onChange={(e) =>
                  edit({ events: [...config.events, { ...EVENT_TEMPLATES[e.target.value]! }] })
                }
              >
                <option value="" disabled>
                  Add an event…
                </option>
                {Object.keys(EVENT_TEMPLATES).map((k) => (
                  <option key={k} value={k}>
                    {EVENT_NAMES[k]}
                  </option>
                ))}
              </select>
            }
          >
            {config.events.length === 0 && (
              <p className="text-muted">No scheduled events. You can also inject them live.</p>
            )}
            <ul className="grid gap-3">
              {config.events.map((event, i) => (
                <li key={i} className="flex flex-wrap items-end gap-3 rounded bg-raised p-3">
                  <div className="w-full font-medium">{EVENT_NAMES[event.type] ?? event.type}</div>
                  {EVENT_FIELDS.filter(([key]) => key in event).map(([key, label]) => (
                    <div key={key} className="w-32">
                      <Field label={label}>
                        <input
                          className={inputClass}
                          type={key === "target" ? "text" : "number"}
                          step="any"
                          value={(event[key] as string | number | null) ?? ""}
                          onChange={(e) =>
                            editEvent(i, {
                              [key]:
                                key === "target"
                                  ? e.target.value
                                  : e.target.value === ""
                                    ? null
                                    : e.target.valueAsNumber,
                            })
                          }
                        />
                      </Field>
                    </div>
                  ))}
                  <Button
                    onClick={() => edit({ events: config.events.filter((_, j) => j !== i) })}
                  >
                    Remove
                  </Button>
                </li>
              ))}
            </ul>
          </Panel>
        </div>
      </div>
    </>
  );
}
