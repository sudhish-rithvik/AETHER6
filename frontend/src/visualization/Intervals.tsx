import { number } from "../services/format";
import type { Difference } from "../types/api";

export type Verdict = "better" | "worse" | "unclear";

/** A difference counts only if it is significant after the correction for several tests. */
export function verdict(d: Difference, better: 1 | -1): Verdict {
  if (d.p_adjusted >= 0.05 || d.mean === 0) return "unclear";
  return d.mean * better > 0 ? "better" : "worse";
}

const COLOURS: Record<Verdict, string> = {
  better: "var(--series-1)",
  worse: "var(--series-2)",
  unclear: "var(--muted)",
};
export const VERDICTS: Record<Verdict, string> = {
  better: "clearly better",
  worse: "clearly worse",
  unclear: "no clear difference",
};

export function signed(value: number, digits: number): string {
  return `${value > 0 ? "+" : ""}${number(value, digits)}`;
}

interface Props {
  rows: { label: string; difference: Difference }[];
  better: 1 | -1;
  unit: string;
  digits: number;
}

/** Differences with 95 % confidence intervals around a common zero line. */
export function Intervals({ rows, better, unit, digits }: Props) {
  const ends = rows.flatMap((r) => [r.difference.low, r.difference.high, 0]);
  const low = Math.min(...ends);
  const span = Math.max(...ends) - low || 1;
  const x = (value: number) => 2 + (96 * (value - low)) / span;
  return (
    <ul className="num">
      {rows.map(({ label, difference: d }) => {
        const v = verdict(d, better);
        const text = `${signed(d.mean, digits)} ${unit} [${signed(d.low, digits)}, ${signed(d.high, digits)}]`;
        return (
          <li
            key={label}
            className="grid grid-cols-[11rem_minmax(6rem,1fr)] items-center gap-x-3 border-t border-line py-1.5 lg:grid-cols-[11rem_minmax(6rem,1fr)_20rem]"
          >
            <span>{label}</span>
            <svg viewBox="0 0 100 16" preserveAspectRatio="none" className="h-4 w-full" aria-hidden="true">
              <title>{text}</title>
              <line x1={x(0)} x2={x(0)} y1={0} y2={16} stroke="var(--muted)" vectorEffect="non-scaling-stroke" />
              <line
                x1={x(d.low)}
                x2={x(d.high)}
                y1={8}
                y2={8}
                stroke={COLOURS[v]}
                strokeWidth={2}
                vectorEffect="non-scaling-stroke"
              />
              <line
                x1={x(d.mean)}
                x2={x(d.mean)}
                y1={8}
                y2={8}
                stroke={COLOURS[v]}
                strokeWidth={9}
                strokeLinecap="round"
                vectorEffect="non-scaling-stroke"
              />
            </svg>
            <span className="col-span-2 lg:col-span-1">
              {text}, <span className="text-muted">{VERDICTS[v]}</span>
            </span>
          </li>
        );
      })}
    </ul>
  );
}
