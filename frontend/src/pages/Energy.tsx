import { PageTitle, Panel, StateBadge, Tile } from "../components/ui";
import { SavingsPanel } from "../components/SavingsPanel";
import { number, percent } from "../services/format";
import { useNetwork } from "../stores/network";
import { stationLook } from "../visualization/NetworkMap";
import { TimeSeries } from "../visualization/TimeSeries";

export default function Energy() {
  const stations = useNetwork((s) => s.stations);
  const row = useNetwork((s) => s.rows.at(-1));
  const runId = useNetwork((s) => s.simulation?.run_id);
  const peak = Math.max(...stations.map((s) => s.power_w), 1);
  return (
    <>
      <PageTitle note="Simulated consumption under the EARTH-based power model. The Aether6 controller saves energy by itself; choose it on the Scenarios page.">
        Energy
      </PageTitle>
      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile label="Network power" value={`${number(row?.power_w)} W`} />
        <Tile
          label="Energy efficiency"
          value={`${number(row?.energy_efficiency_kbit_per_j)} kbit/J`}
        />
        <Tile label="Asleep" value={number(row?.sleeping_base_stations)} />
        <Tile label="Quality targets met" value={percent(row?.qos_satisfied_ratio)} />
      </div>
      <div className="grid gap-4 xl:grid-cols-2">
        <TimeSeries
          title="Network power"
          unit="W"
          digits={0}
          series={[{ key: "power_w", name: "Power", colour: "--series-1" }]}
        />
        <TimeSeries
          title="Energy efficiency"
          unit="kbit/J"
          digits={0}
          series={[
            { key: "energy_efficiency_kbit_per_j", name: "Efficiency", colour: "--series-1" },
          ]}
        />
      </div>
      <div className="mt-4">
        <SavingsPanel key={runId} />
      </div>
      <div className="mt-4">
        <Panel title="Power by station">
          {stations.length === 0 ? (
            <p className="text-muted">Start the simulation to see data.</p>
          ) : (
            <table className="num w-full">
              <thead className="text-left text-xs text-muted">
                <tr>
                  <th className="py-1 font-normal">Station</th>
                  <th className="font-normal">State</th>
                  <th className="text-right font-normal">Load</th>
                  <th className="pr-3 text-right font-normal">Power</th>
                  <th className="w-1/2" aria-hidden="true" />
                </tr>
              </thead>
              <tbody>
                {stations.map((s) => (
                  <tr key={s.base_station_id} className="border-t border-line">
                    <td className="py-1.5">{s.base_station_id}</td>
                    <td>
                      <StateBadge {...stationLook(s)} />
                    </td>
                    <td className="text-right">{percent(s.resource_utilisation, 0)}</td>
                    <td className="pr-3 text-right">{number(s.power_w)} W</td>
                    <td aria-hidden="true">
                      <div
                        className="h-3 rounded-r"
                        style={{ width: `${(s.power_w / peak) * 100}%`, background: "var(--series-1)" }}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>
      </div>
    </>
  );
}
