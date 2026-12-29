import { useState } from "react";
import { InjectPanel } from "../components/InjectPanel";
import { Button, PageTitle, Panel, StateBadge } from "../components/ui";
import { api } from "../services/api";
import { number, percent } from "../services/format";
import { attempt, useNetwork } from "../stores/network";
import { useTheme } from "../stores/theme";
import { type Layers, NetworkMap, stationLook } from "../visualization/NetworkMap";
import { rampColours, SINR_RANGE } from "../visualization/scale";

const LAYERS: [keyof Layers, string][] = [
  ["signal", "Signal quality"],
  ["borders", "Cell borders"],
  ["links", "Connections"],
  ["devices", "Devices"],
];

function StationPanel({ id }: { id: string }) {
  const station = useNetwork((s) => s.stations.find((b) => b.base_station_id === id));
  const site = useNetwork((s) => s.topology?.base_stations.find((b) => b.id === id));
  const status = useNetwork((s) => s.simulation?.status);
  const [draft, setDraft] = useState<number | null>(null);
  if (!station || !site) {
    return (
      <Panel title={id}>
        <p className="text-muted">Start the simulation to see this station's telemetry.</p>
      </Panel>
    );
  }
  const look = stationLook(station);
  const steerable = status === "running" || status === "paused";
  const power = draft ?? station.tx_power_dbm;
  const rows: [string, string][] = [
    ["Type", station.cell_type === "macro" ? "Macro cell" : "Small cell"],
    ["Connected devices", number(station.connected_devices)],
    ["Radio load", percent(station.resource_utilisation, 0)],
    [
      "Backhaul load",
      percent(station.backhaul_utilisation, 0) +
        (station.backhaul_relay ? ` via ${station.backhaul_relay}` : ""),
    ],
    ["Backhaul capacity", `${number(station.backhaul_capacity_mbps)} Mbit/s`],
    ["Handover bias", `${number(station.cell_offset_db)} dB`],
    ["Throughput", `${number(station.throughput_mbps, 1)} Mbit/s`],
    ["Offered traffic", `${number(station.offered_traffic_mbps, 1)} Mbit/s`],
    ["Waiting data", `${number(station.queue_mbit, 1)} Mbit`],
    ["Packet loss", percent(station.packet_loss_ratio, 2)],
    ["Mean latency", `${number(station.latency_ms, 1)} ms`],
    ["Median SINR", `${number(station.sinr_p50_db, 1)} dB`],
    ["Weakest 10% SINR", `${number(station.sinr_p10_db, 1)} dB`],
    ["Available bandwidth", `${number(station.available_bandwidth_mhz)} MHz`],
    ["Power draw", `${number(station.power_w)} W`],
    ["Health sensor", percent(station.health_reading, 0)],
    ["Temperature sensor", `${number(station.temperature_c)} °C`],
  ];
  return (
    <Panel title={id} aside={<StateBadge {...look} />}>
      <dl className="num grid grid-cols-[1fr_auto] gap-x-3 gap-y-1">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted">{label}</dt>
            <dd className="text-right">{value}</dd>
          </div>
        ))}
      </dl>
      <label className="mt-4 block">
        <span className="flex justify-between text-muted">
          Transmit power <span className="num text-ink">{number(power, 1)} dBm</span>
        </span>
        <input
          type="range"
          className="w-full"
          disabled={!steerable}
          min={site.min_tx_power_dbm}
          max={site.max_tx_power_dbm}
          step={0.5}
          value={power}
          onChange={(e) => setDraft(e.target.valueAsNumber)}
          onPointerUp={() => draft !== null && void apply(draft)}
          onKeyUp={() => draft !== null && void apply(draft)}
        />
      </label>
      <div className="mt-2 flex gap-2">
        <Button
          disabled={!steerable || station.state !== "active"}
          onClick={() => attempt(() => api.act(id, "sleep"))}
        >
          Put to sleep
        </Button>
        <Button
          disabled={!steerable || station.state !== "sleeping"}
          onClick={() => attempt(() => api.act(id, "wake"))}
        >
          Wake up
        </Button>
      </div>
    </Panel>
  );

  async function apply(value: number) {
    await attempt(() => api.act(id, "set_tx_power", value));
    // Show the station's own reading again once the next sample had time to arrive
    setTimeout(() => setDraft(null), 1500);
  }
}

export default function LiveNetwork() {
  const first = useNetwork((s) => s.topology?.base_stations[0]?.id);
  const ids = useNetwork((s) => s.topology)?.base_stations.map((b) => b.id);
  const dark = useTheme((s) => s.theme) === "dark";
  const [layers, setLayers] = useState<Layers>({
    signal: true,
    borders: true,
    links: false,
    devices: true,
  });
  const [chosen, setChosen] = useState<string | null>(null);
  const selected = chosen && ids?.includes(chosen) ? chosen : first;
  return (
    <>
      <PageTitle note="Select a station to see its telemetry, steer it, or inject a fault.">
        Live network
      </PageTitle>
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div>
          <div className="mb-2 flex flex-wrap gap-4">
            {LAYERS.map(([key, label]) => (
              <label key={key} className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={layers[key]}
                  onChange={(e) => setLayers({ ...layers, [key]: e.target.checked })}
                />
                {label}
              </label>
            ))}
          </div>
          <div className="mx-auto max-w-[calc(100vh-13rem)] min-w-0">
            <NetworkMap layers={layers} selected={selected} onSelect={setChosen} />
            <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-muted">
              {layers.signal && (
                <span className="flex items-center gap-1.5">
                  SINR {SINR_RANGE[0]} dB
                  <span className="flex">
                    {rampColours(dark).map((c) => (
                      <span key={c} className="h-2.5 w-4" style={{ background: c }} />
                    ))}
                  </span>
                  {SINR_RANGE[1]} dB
                </span>
              )}
              <span>● device</span>
              <span>◆ emergency device</span>
              <span>
                <span style={{ color: "var(--critical)" }}>○</span> no service
              </span>
              <span>Ring: radio load</span>
              <span>Grey blocks: buildings</span>
            </div>
            {layers.signal && (
              <p className="mt-1 text-xs text-muted">
                Average signal quality at the current load, without shadowing. Single devices can
                differ by several dB.
              </p>
            )}
          </div>
        </div>
        {selected && (
          <div className="grid gap-4">
            <StationPanel key={selected} id={selected} />
            <InjectPanel stationId={selected} />
          </div>
        )}
      </div>
    </>
  );
}
