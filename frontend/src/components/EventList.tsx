import { clock, describeLog } from "../services/format";
import type { LogEntry } from "../types/api";

export function EventList({ events, empty }: { events: LogEntry[]; empty: string }) {
  if (events.length === 0) return <p className="text-muted">{empty}</p>;
  return (
    <ul className="divide-y divide-line">
      {events.map((e, i) => (
        <li key={i} className="flex gap-3 py-1.5">
          <span className="num w-12 shrink-0 text-muted">{clock(e.time_s)}</span>
          <span className="flex-1">{describeLog(e)}</span>
          <span className="num text-muted">{e.target}</span>
        </li>
      ))}
    </ul>
  );
}
