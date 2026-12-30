import { type ReactNode, useEffect, useState } from "react";
import { PageTitle, Panel, StateBadge } from "../components/ui";
import { api } from "../services/api";
import { clock, number, percent } from "../services/format";
import { attempt, useNetwork } from "../stores/network";
import type { ModelReport, Predictions as Data } from "../types/api";

const MODEL_NAMES: Record<string, string> = {
  health_threshold: "Health sensor threshold",
  logistic_regression: "Logistic regression",
  random_forest: "Random forest",
  gradient_boosting: "Gradient boosting",
  gru: "GRU",
  lstm: "LSTM",
  persistence: "Last value",
  moving_average_10s: "Average of 10 s",
  moving_average_60s: "Average of 60 s",
  exponential_smoothing: "Exponential smoothing",
  linear_trend: "Linear trend",
  ridge_regression: "Ridge regression",
  z_score: "Z-score",
  isolation_forest: "Isolation forest",
  one_class_svm: "One-class SVM",
};
const IN_USE = { failure: "gradient_boosting", load: "gradient_boosting", anomaly: "one_class_svm" };

function Table({ head, rows }: { head: string[]; rows: ReactNode[][] }) {
  return (
    <div className="overflow-x-auto">
      <table className="num w-full text-right">
        <thead className="text-xs text-muted">
          <tr>
            {head.map((h, i) => (
              <th key={h} className={`py-1 pr-3 font-normal ${i === 0 ? "text-left" : ""}`}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-t border-line">
              {row.map((cell, j) => (
                <td key={j} className={`py-1.5 pr-3 ${j === 0 ? "text-left" : ""}`}>
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Bar({ value, limit }: { value: number | null; limit?: number }) {
  return (
    <span className="flex items-center justify-end gap-2">
      <span className="relative hidden h-2 w-24 rounded bg-raised sm:block" aria-hidden="true">
        <span
          className="absolute inset-y-0 left-0 rounded"
          style={{ width: `${(value ?? 0) * 100}%`, background: "var(--series-1)" }}
        />
        {limit !== undefined && (
          <span
            className="absolute -inset-y-0.5 w-0.5"
            style={{ left: `${limit * 100}%`, background: "var(--ink)" }}
          />
        )}
      </span>
      <span className="w-12">{percent(value, 0)}</span>
    </span>
  );
}

function Live({ data }: { data: Data }) {
  const load = useNetwork((s) => s.stations);
  const now = new Map(load.map((s) => [s.base_station_id, s.resource_utilisation]));
  return (
    <>
      <Table
        head={[
          "Station",
          "Assessment",
          `Failure within ${data.failure_horizon_s} s`,
          "Load now",
          ...data.load_horizons_s.map((h) => `Load in ${h} s`),
          "Unusualness",
        ]}
        rows={data.stations.map((s) => {
          const failing = (s.failure_probability ?? 0) >= data.failure_threshold;
          const odd = (s.anomaly ?? 0) > 1;
          const look =
            s.failure_probability === null
              ? { colour: "var(--muted)", symbol: "–", label: "Not active" }
              : failing
                ? { colour: "var(--critical)", symbol: "!", label: "Failure expected" }
                : odd
                  ? { colour: "var(--warning)", symbol: "?", label: "Unusual" }
                  : { colour: "var(--good)", symbol: "", label: "Normal" };
          return [
            s.base_station_id,
            <StateBadge key="s" {...look} />,
            <Bar key="b" value={s.failure_probability} limit={data.failure_threshold} />,
            percent(now.get(s.base_station_id), 0),
            ...s.load.map((v, i) => (
              <span key={i}>
                {percent(v, 0)}{" "}
                <span className="text-xs text-muted">≤ {percent(s.load_upper[i], 0)}</span>
              </span>
            )),
            number(s.anomaly, 1),
          ];
        })}
      />
      <p className="mt-2 text-xs text-muted">
        Predicted at {clock(data.time_s)}. The line on the bar is the alarm threshold. “≤” is the
        bound that the load should stay below nine times out of ten. Unusualness above 1 is rarer
        than 99% of normal operation.
      </p>
    </>
  );
}

function name(key: string, used: string): ReactNode {
  return (
    <>
      {MODEL_NAMES[key] ?? key}
      {key === used && <span className="ml-2 text-xs text-muted">in use</span>}
    </>
  );
}

export default function Predictions() {
  const data = useNetwork((s) => s.predictions);
  const [report, setReport] = useState<ModelReport | null | undefined>(undefined);
  useEffect(() => {
    void attempt(async () => setReport(await api.models()));
  }, []);
  if (report === undefined) return <PageTitle>Predictions</PageTitle>;
  if (report === null) {
    return (
      <>
        <PageTitle>Predictions</PageTitle>
        <Panel title="No models have been trained yet">
          <p>
            Run <code>make models</code> in the project folder, then restart the server. This
            simulates a few hundred runs with random faults and trains on them; it takes some
            minutes.
          </p>
        </Panel>
      </>
    );
  }
  return (
    <>
      <PageTitle note="Models trained on simulated runs. The controllers use the health sensor instead, because no model did better.">
        Predictions
      </PageTitle>
      <div className="grid gap-4">
        <Panel title="Live">
          {data ? (
            <Live data={data} />
          ) : (
            <p className="text-muted">Predictions start after the first minute of a run.</p>
          )}
        </Panel>
        <Panel title={`Failure within ${report.failure_horizon_s} s: test results`}>
          <Table
            head={["Model", "Precision-recall area", "95% interval", "Failures found", "Median warning", "False alarms per station-hour"]}
            rows={Object.entries(report.failure).map(([key, r]) => [
              name(key, IN_USE.failure),
              number(r.pr_auc, 3),
              `${number(r.pr_auc_interval[0], 2)} – ${number(r.pr_auc_interval[1], 2)}`,
              `${r.events.all.detected} of ${r.events.all.failures}`,
              `${number(r.events.all.median_lead_s)} s`,
              number(r.events.all.false_alarms_per_station_hour, 2),
            ])}
          />
          <p className="mt-2 text-xs text-muted">
            {report.runs.test} runs that no model saw during training. Overlapping intervals mean no
            clear difference. Some failures come without any warning and cannot be predicted.
          </p>
        </Panel>
        <div className="grid gap-4 xl:grid-cols-2">
          <Panel title="Radio load forecast: mean absolute error">
            <Table
              head={["Model", "10 s ahead", "30 s ahead", "60 s ahead"]}
              rows={Object.entries(report.load).map(([key, r]) => [
                name(key, IN_USE.load),
                percent(r["10s"].mae),
                percent(r["30s"].mae),
                percent(r["60s"].mae),
              ])}
            />
          </Panel>
          <Panel title="Anomaly detection: faults found">
            <Table
              head={["Model", "ROC area", "Wear", "Backhaul", "Interference", "False alarms"]}
              rows={Object.entries(report.anomaly).map(([key, r]) => [
                name(key, IN_USE.anomaly),
                number(r.roc_auc, 3),
                percent(r.recall.degradation, 0),
                percent(r.recall.backhaul, 0),
                percent(r.recall.interference, 0),
                percent(r.false_alarm_rate),
              ])}
            />
          </Panel>
        </div>
      </div>
    </>
  );
}
