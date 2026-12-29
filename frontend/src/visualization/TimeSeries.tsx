import { lazy, Suspense, useCallback, useState } from "react";
import { clock, number } from "../services/format";
import { useNetwork } from "../stores/network";
import type { Ink } from "./Chart";

const Chart = lazy(() => import("./Chart"));
const HEIGHT = 190;

export interface Series {
  key: string;
  name: string;
  colour: "--series-1" | "--series-2" | "--series-3";
}

interface Props {
  title: string;
  unit: string;
  series: Series[];
  digits?: number;
  factor?: number;
  max?: number;
  /** Other rows than the network telemetry; each needs `timestamp_s`. */
  rows?: object[];
  empty?: string;
}

type Row = Record<string, number | null> & { timestamp_s: number };

/** Limit the points drawn; every n-th sample is kept, and always the last one. */
export function thin<T>(rows: T[], limit: number): T[] {
  const step = Math.ceil(rows.length / limit);
  return step <= 1 ? rows : rows.filter((_, i) => (rows.length - 1 - i) % step === 0);
}

export function TimeSeries({
  title,
  unit,
  series,
  digits = 1,
  factor = 1,
  max,
  rows,
  empty = "Start the simulation to see data.",
}: Props) {
  const network = useNetwork((s) => s.rows);
  const all = (rows ?? network) as Row[];
  const [table, setTable] = useState(false);
  const last = all.at(-1);
  const value = (row: Row | undefined, key: string) => {
    const raw = row?.[key];
    return raw === null || raw === undefined ? null : raw * factor;
  };

  const option = useCallback(
    (ink: Ink) => {
      const text = { color: ink("--muted"), fontSize: 11 };
      return {
        grid: { left: 44, right: 12, top: 10, bottom: 22 },
        tooltip: {
          trigger: "axis" as const,
          backgroundColor: ink("--raised"),
          borderColor: ink("--line"),
          textStyle: { color: ink("--ink"), fontSize: 12 },
          axisPointer: { type: "line" as const, lineStyle: { color: ink("--muted") } },
          valueFormatter: (v: unknown) =>
            typeof v === "number" ? `${number(v, digits)} ${unit}` : "–",
        },
        xAxis: {
          type: "value" as const,
          min: "dataMin",
          max: "dataMax",
          axisLabel: { ...text, formatter: (v: number) => clock(v), hideOverlap: true },
          axisLine: { lineStyle: { color: ink("--line") } },
          axisTick: { show: false },
          splitLine: { show: false },
          axisPointer: { label: { formatter: (p: { value: unknown }) => clock(Number(p.value)) } },
        },
        yAxis: {
          type: "value" as const,
          min: 0,
          max,
          splitNumber: 3,
          interval: max === undefined ? undefined : max / 4,
          axisLabel: text,
          splitLine: { lineStyle: { color: ink("--line") } },
        },
        series: series.map((s) => ({
          type: "line" as const,
          name: s.name,
          showSymbol: false,
          lineStyle: { width: 2, color: ink(s.colour) },
          itemStyle: { color: ink(s.colour) },
          data: thin(all, 600).map((row) => [row.timestamp_s, value(row, s.key)]),
        })),
      };
    },
    // `value` depends only on `factor`, and `series` is a constant of each call site
    // oxlint-disable-next-line react/exhaustive-deps
    [all, unit, digits, factor, max],
  );

  return (
    <section className="rounded border border-line bg-surface p-3" aria-label={title}>
      <header className="mb-1 flex flex-wrap items-center gap-x-4 gap-y-1">
        <h3 className="font-medium">
          {title} <span className="font-normal text-muted">({unit})</span>
        </h3>
        {series.length > 1 &&
          series.map((s) => (
            <span key={s.key} className="flex items-center gap-1.5 text-xs text-muted">
              <span className="h-0.5 w-3.5" style={{ background: `var(${s.colour})` }} />
              {s.name}
              <span className="num text-ink">{number(value(last, s.key), digits)}</span>
            </span>
          ))}
        <button
          type="button"
          aria-pressed={table}
          onClick={() => setTable(!table)}
          className="ml-auto text-xs text-muted underline-offset-2 hover:underline"
        >
          {table ? "Chart" : "Table"}
        </button>
      </header>
      {all.length === 0 ? (
        <p className="grid place-items-center text-muted" style={{ height: HEIGHT }}>
          {empty}
        </p>
      ) : table ? (
        <div className="overflow-auto" style={{ height: HEIGHT }}>
          <table className="num w-full text-right text-xs">
            <thead className="sticky top-0 bg-surface text-muted">
              <tr>
                <th className="font-normal">Time</th>
                {series.map((s) => (
                  <th key={s.key} className="font-normal">
                    {s.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {all
                .slice(-100)
                .reverse()
                .map((row) => (
                  <tr key={row.timestamp_s}>
                    <td>{clock(row.timestamp_s)}</td>
                    {series.map((s) => (
                      <td key={s.key}>{number(value(row, s.key), digits)}</td>
                    ))}
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Suspense fallback={<div style={{ height: HEIGHT }} />}>
          <Chart label={`${title} over simulated time`} height={HEIGHT} option={option} />
        </Suspense>
      )}
    </section>
  );
}
