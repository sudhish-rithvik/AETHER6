import { create } from "zustand";
import { api } from "../services/api";
import type {
  ControllerAction,
  Decision,
  Devices,
  Experiment,
  Frame,
  Incident,
  LogEntry,
  NetworkRow,
  Predictions,
  SimulationState,
  Station,
  Topology,
  TwinState,
} from "../types/api";

const MAX_ROWS = 3600;
const RETRY_MS = 1500;

interface NetworkStore {
  connected: boolean;
  simulation: SimulationState | null;
  stations: Station[];
  devices: Devices | null;
  topology: Topology | null;
  rowsRun: string;
  rows: NetworkRow[];
  eventsRun: string;
  events: LogEntry[];
  healingRun: string;
  incidents: Incident[];
  actions: ControllerAction[];
  decisions: Decision[];
  autonomous: boolean;
  predictions: Predictions | null;
  twin: TwinState | null;
  experiments: Experiment[];
  notice: string | null;
  applyFrame: (frame: Frame) => void;
  applyRows: (runId: string, rows: NetworkRow[]) => void;
  applyEvents: (runId: string, events: LogEntry[]) => void;
  applyHealing: (runId: string, incidents: Incident[], actions: ControllerAction[]) => void;
  notify: (message: string | null) => void;
}

export const useNetwork = create<NetworkStore>()((set) => ({
  connected: false,
  simulation: null,
  stations: [],
  devices: null,
  topology: null,
  rowsRun: "",
  rows: [],
  eventsRun: "",
  events: [],
  healingRun: "",
  incidents: [],
  actions: [],
  decisions: [],
  autonomous: true,
  predictions: null,
  twin: null,
  experiments: [],
  notice: null,
  applyFrame: (frame) =>
    set((state) => {
      const runId = frame.simulation.run_id;
      return {
        simulation: frame.simulation,
        stations: frame.base_stations,
        devices: frame.devices,
        // A new run starts empty, even before its first telemetry arrives
        rows: state.rowsRun === runId ? state.rows : [],
        rowsRun: runId,
        events: state.eventsRun === runId ? state.events : [],
        eventsRun: runId,
        incidents: state.healingRun === runId ? state.incidents : [],
        actions: state.healingRun === runId ? state.actions : [],
        decisions: state.healingRun === runId ? state.decisions : [],
        healingRun: runId,
      };
    }),
  applyRows: (runId, rows) =>
    set((state) => ({
      rowsRun: runId,
      rows: [...(state.rowsRun === runId ? state.rows : []), ...rows].slice(-MAX_ROWS),
    })),
  applyEvents: (runId, events) =>
    set((state) => ({
      eventsRun: runId,
      events: [...(state.eventsRun === runId ? state.events : []), ...events],
    })),
  applyHealing: (runId, incidents, actions) =>
    set((state) => ({
      healingRun: runId,
      incidents,
      actions: [...(state.healingRun === runId ? state.actions : []), ...actions],
    })),
  notify: (notice) => set({ notice }),
}));

/** Run an API call and show its error, if any, to the user. Resolves to whether it succeeded. */
export async function attempt(action: () => Promise<unknown>): Promise<boolean> {
  try {
    await action();
    useNetwork.getState().notify(null);
    return true;
  } catch (error) {
    useNetwork.getState().notify(error instanceof Error ? error.message : String(error));
    return false;
  }
}

/** Open all streams and keep them open. Returns a function that closes them. */
export function connect(): () => void {
  let closed = false;
  const sockets = new Set<WebSocket>();

  function open(path: string, onOpen: () => void, onMessage: (data: never) => void) {
    if (closed) return;
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${scheme}://${location.host}${path}`);
    sockets.add(socket);
    socket.onopen = onOpen;
    socket.onmessage = (event) => onMessage(JSON.parse(event.data as string) as never);
    socket.onclose = () => {
      sockets.delete(socket);
      if (path === "/ws/network") useNetwork.setState({ connected: false });
      if (!closed) setTimeout(() => open(path, onOpen, onMessage), RETRY_MS);
    };
  }

  let topologyRun = "";
  open(
    "/ws/network",
    () => useNetwork.setState({ connected: true }),
    (frame: Frame) => {
      useNetwork.getState().applyFrame(frame);
      if (frame.simulation.run_id !== topologyRun) {
        topologyRun = frame.simulation.run_id;
        api
          .topology()
          .then((topology) => useNetwork.setState({ topology }))
          .catch(() => {
            topologyRun = ""; // try again with the next frame
          });
      }
    },
  );
  // The server replays the whole history on a new connection, so start from nothing
  open(
    "/ws/telemetry",
    () => useNetwork.setState({ rows: [] }),
    (m: { run_id: string; rows: NetworkRow[] }) => useNetwork.getState().applyRows(m.run_id, m.rows),
  );
  open(
    "/ws/events",
    () => useNetwork.setState({ events: [] }),
    (m: { run_id: string; events: LogEntry[] }) =>
      useNetwork.getState().applyEvents(m.run_id, m.events),
  );
  open(
    "/ws/healing",
    () => useNetwork.setState({ incidents: [], actions: [] }),
    (m: {
      run_id: string;
      incidents: Incident[];
      actions: ControllerAction[];
      decisions: Decision[];
      autonomous: boolean;
    }) => {
      useNetwork.getState().applyHealing(m.run_id, m.incidents, m.actions);
      useNetwork.setState({ decisions: m.decisions, autonomous: m.autonomous });
    },
  );
  open(
    "/ws/predictions",
    () => {},
    (m: { predictions: Predictions | null }) =>
      useNetwork.setState({ predictions: m.predictions }),
  );
  open(
    "/ws/twin",
    () => {},
    (m: { twin: TwinState | null }) => useNetwork.setState({ twin: m.twin }),
  );
  open(
    "/ws/experiments",
    () => {},
    (m: { experiments: Experiment[] }) => useNetwork.setState({ experiments: m.experiments }),
  );
  return () => {
    closed = true;
    for (const socket of sockets) socket.close();
  };
}
