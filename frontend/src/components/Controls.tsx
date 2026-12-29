import { api } from "../services/api";
import { clock, CONTROLLER_NAMES } from "../services/format";
import { attempt, useNetwork } from "../stores/network";
import { useTheme } from "../stores/theme";
import type { Status } from "../types/api";
import { Button } from "./ui";

const STATUS: Record<Status, string> = {
  idle: "No simulation",
  ready: "Ready",
  running: "Running",
  paused: "Paused",
  stopped: "Stopped",
  finished: "Finished",
  error: "Error",
};
const SPEEDS = [1, 2, 5, 10, 50, 0];

export function Controls() {
  const simulation = useNetwork((s) => s.simulation);
  const connected = useNetwork((s) => s.connected);
  const { theme, toggle } = useTheme();
  const status = simulation?.status ?? "idle";
  const active = status === "running" || status === "paused";
  const progress = simulation?.duration_s ? simulation.time_s / simulation.duration_s : 0;
  return (
    <header className="flex flex-wrap items-center gap-3 border-b border-line bg-surface px-4 py-2.5">
      <div className="min-w-44">
        <div className="font-medium">{simulation?.name ?? "Aether6"}</div>
        <div className="num text-xs text-muted">
          {connected ? STATUS[status] : "Disconnected, retrying"} · seed {simulation?.seed ?? "–"}
          {simulation &&
            simulation.controller !== "none" &&
            ` · ${CONTROLLER_NAMES[simulation.controller] ?? simulation.controller}`}
          {simulation && simulation.manual_actions > 0 && " · steered by hand"}
        </div>
      </div>
      <div className="flex gap-2">
        {status === "running" ? (
          <Button primary onClick={() => attempt(() => api.control("pause"))}>
            Pause
          </Button>
        ) : status === "stopped" || status === "finished" || status === "error" ? (
          <Button primary onClick={() => attempt(() => api.control("reset"))}>
            Reset
          </Button>
        ) : (
          <Button
            primary
            disabled={!connected || (status !== "ready" && status !== "paused")}
            onClick={() => attempt(() => api.control(status === "paused" ? "resume" : "start"))}
          >
            {status === "paused" ? "Resume" : "Start"}
          </Button>
        )}
        <Button disabled={!active} onClick={() => attempt(() => api.control("stop"))}>
          Stop
        </Button>
      </div>
      <label className="flex items-center gap-2 text-muted">
        Speed
        <select
          className="rounded border border-line bg-page px-2 py-1.5 text-ink"
          value={simulation?.speed ?? 1}
          onChange={(e) => attempt(() => api.setSpeed(Number(e.target.value)))}
        >
          {SPEEDS.map((s) => (
            <option key={s} value={s}>
              {s === 0 ? "Maximum" : `${s}×`}
            </option>
          ))}
        </select>
      </label>
      <div className="flex min-w-48 flex-1 items-center gap-2">
        <div
          className="h-1.5 flex-1 overflow-hidden rounded bg-raised"
          role="progressbar"
          aria-label="Simulation progress"
          aria-valuenow={Math.round(progress * 100)}
        >
          <div className="h-full bg-accent" style={{ width: `${progress * 100}%` }} />
        </div>
        <span className="num text-muted" data-testid="clock">
          {clock(simulation?.time_s ?? 0)} / {clock(simulation?.duration_s ?? 0)}
        </span>
      </div>
      <span className="rounded border border-line px-2 py-1 text-xs text-muted">Simulated data</span>
      <Button onClick={toggle}>{theme === "dark" ? "Light" : "Dark"} mode</Button>
    </header>
  );
}
