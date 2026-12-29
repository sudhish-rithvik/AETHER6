import { Link } from "react-router";
import { EventList } from "../components/EventList";
import { PageTitle, Panel, Tile } from "../components/ui";
import { activeEvents, clock, INCIDENT_NAMES, number, percent } from "../services/format";
import { useNetwork } from "../stores/network";
import { NetworkMap } from "../visualization/NetworkMap";
import { TimeSeries } from "../visualization/TimeSeries";

export default function Overview() {
  const row = useNetwork((s) => s.rows.at(-1));
  const events = useNetwork((s) => s.events);
  const incidents = useNetwork((s) => s.incidents);
  const controlled = useNetwork((s) => s.simulation?.controller !== "none");
  const openIncidents = incidents.filter((i) => i.closed_s === null);
  const total = useNetwork((s) => s.topology?.base_stations.length);
  const deviceCount = useNetwork((s) => s.devices?.device_id.length);
  const idle = [
    row?.sleeping_base_stations ? `${row.sleeping_base_stations} asleep` : "",
    row?.failed_base_stations ? `${row.failed_base_stations} failed` : "",
  ].filter(Boolean);
  return (
    <>
      <PageTitle>Overview</PageTitle>
      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile
          label="Active base stations"
          value={`${number(row?.active_base_stations)} of ${number(total)}`}
          note={idle.join(", ") || undefined}
        />
        <Tile
          label="Connected devices"
          value={`${number(row?.connected_devices)} of ${number(deviceCount)}`}
        />
        <Tile
          label="Availability"
          value={percent(row?.availability)}
          note={`Emergency devices ${percent(row?.critical_availability)}`}
        />
        <Tile label="Quality targets met" value={percent(row?.qos_satisfied_ratio)} />
        <Tile
          label="Throughput"
          value={`${number(row?.throughput_mbps)} Mbit/s`}
          note={`${number(row?.offered_traffic_mbps)} Mbit/s offered`}
        />
        <Tile
          label="Mean latency"
          value={`${number(row?.latency_mean_ms, 1)} ms`}
          note={`95th percentile ${number(row?.latency_p95_ms, 1)} ms`}
        />
        <Tile label="Packet loss" value={percent(row?.packet_loss_ratio, 2)} />
        <Tile
          label="Power"
          value={`${number(row?.power_w)} W`}
          note={`${number(row?.energy_efficiency_kbit_per_j)} kbit/J`}
        />
      </div>
      <div className="grid gap-4 lg:grid-cols-[1fr_20rem]">
        <div className="grid content-start gap-4 xl:grid-cols-2">
          <TimeSeries
            title="Traffic"
            unit="Mbit/s"
            digits={0}
            series={[
              { key: "throughput_mbps", name: "Delivered", colour: "--series-1" },
              { key: "offered_traffic_mbps", name: "Offered", colour: "--series-2" },
            ]}
          />
          <TimeSeries
            title="Latency"
            unit="ms"
            series={[
              { key: "latency_mean_ms", name: "Mean", colour: "--series-1" },
              { key: "latency_p95_ms", name: "95th percentile", colour: "--series-2" },
            ]}
          />
          <TimeSeries
            title="Service"
            unit="%"
            factor={100}
            max={100}
            series={[
              { key: "availability", name: "Available", colour: "--series-1" },
              { key: "qos_satisfied_ratio", name: "Quality targets met", colour: "--series-2" },
            ]}
          />
          <TimeSeries
            title="Packet loss"
            unit="%"
            digits={2}
            factor={100}
            series={[{ key: "packet_loss_ratio", name: "Lost", colour: "--series-1" }]}
          />
        </div>
        <div className="grid content-start gap-4">
          <Panel
            title="Network"
            aside={
              <Link to="/network" className="text-accent hover:underline">
                Open map
              </Link>
            }
          >
            <NetworkMap
              compact
              layers={{ signal: false, borders: false, links: false, devices: true }}
            />
          </Panel>
          {controlled && (
            <Panel
              title="Open incidents"
              aside={
                <Link to="/healing" className="text-accent hover:underline">
                  Details
                </Link>
              }
            >
              {openIncidents.length === 0 ? (
                <p className="text-muted">The controller sees no problem.</p>
              ) : (
                <ul>
                  {openIncidents.map((i) => (
                    <li key={i.id} className="flex gap-3 py-1">
                      <span className="num w-12 text-muted">{clock(i.opened_s)}</span>
                      <span className="flex-1">{INCIDENT_NAMES[i.kind] ?? i.kind}</span>
                      <span className="text-muted">{i.station}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          )}
          <Panel title="Active events">
            <EventList events={activeEvents(events)} empty="Nothing out of the ordinary." />
          </Panel>
        </div>
      </div>
    </>
  );
}
