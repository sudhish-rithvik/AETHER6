import type {
  Config,
  Coverage,
  Dependencies,
  Evaluation,
  Experiment,
  ExperimentRequest,
  ExperimentResults,
  ModelReport,
  Preset,
  SavedScenario,
  Savings,
  SimulationEvent,
  StoredRun,
  Topology,
  WhatIfAction,
} from "../types/api";

export class ApiError extends Error {}

interface Problem {
  loc: (string | number)[];
  msg: string;
}

export function describeError(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return (detail as Problem[])
      .map((p) => `${p.loc.filter((part) => part !== "body").join(".")}: ${p.msg}`)
      .join("\n");
  }
  return `The server answered with an error (${status}).`;
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("The Aether6 server is not reachable.");
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new ApiError(describeError(payload?.detail, response.status));
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export const api = {
  control: (command: "start" | "pause" | "resume" | "stop" | "reset") =>
    call("POST", `/simulation/${command}`),
  setSpeed: (speed: number) => call("PUT", "/simulation/speed", { speed }),
  create: (config: Config, controller: string) =>
    call("POST", "/simulation/create", { config, controller }),
  controllers: () => call<string[]>("GET", "/controllers"),
  config: () => call<Config>("GET", "/simulation/config"),
  inject: (event: SimulationEvent) => call("POST", "/events", { event }),
  topology: () => call<Topology>("GET", "/network/topology"),
  coverage: () => call<Coverage>("GET", "/network/coverage?columns=60"),
  act: (id: string, action: "sleep" | "wake" | "set_tx_power", value?: number) =>
    call("POST", `/network/base-stations/${encodeURIComponent(id)}/action`, { action, value }),
  presets: () => call<Preset[]>("GET", "/presets"),
  scenarios: () => call<SavedScenario[]>("GET", "/scenarios"),
  saveScenario: (config: Config) => call("PUT", "/scenarios", config),
  deleteScenario: (id: number) => call("DELETE", `/scenarios/${id}`),
  validate: (config: unknown) => call<Config>("POST", "/scenarios/validate", config),
  models: () => call<ModelReport | null>("GET", "/models"),
  evaluate: (body: {
    options: { name: string; actions: WhatIfAction[] }[];
    horizon_s: number;
    assumed_failures: Record<string, number>;
  }) => call<Evaluation>("POST", "/twin/evaluate", body),
  healingMode: (autonomous: boolean) => call("PUT", "/healing/mode", { autonomous }),
  plan: () => call("POST", "/healing/evaluate"),
  decide: (verb: "execute" | "rollback", decision: number) =>
    call("POST", `/healing/${verb}`, { decision }),
  dependencies: () => call<Dependencies | null>("GET", "/twin/dependencies"),
  savings: () => call<Savings | null>("GET", "/energy/recommendations"),
  runs: () => call<StoredRun[]>("GET", "/runs"),
  experimentControllers: () =>
    call<{ id: string; label: string }[]>("GET", "/experiments/controllers"),
  createExperiment: (body: ExperimentRequest) => call<Experiment>("POST", "/experiments", body),
  experiment: (id: number, verb: "start" | "cancel") => call("POST", `/experiments/${id}/${verb}`),
  deleteExperiment: (id: number) => call("DELETE", `/experiments/${id}`),
  experimentResults: (id: number) =>
    call<ExperimentResults>("GET", `/experiments/${id}/results`),
};
