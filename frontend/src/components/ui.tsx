import type { ButtonHTMLAttributes, ReactNode } from "react";

export function Panel({ title, children, aside }: { title: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section className="min-w-0 rounded border border-line bg-surface p-4" aria-label={title}>
      <header className="mb-3 flex items-center justify-between gap-2">
        <h2 className="font-medium">{title}</h2>
        {aside}
      </header>
      {children}
    </section>
  );
}

export function Tile({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="rounded border border-line bg-surface px-3 py-2.5">
      <div className="text-xs text-muted">{label}</div>
      <div className="mt-0.5 text-xl font-semibold">{value}</div>
      {note && <div className="text-xs text-muted">{note}</div>}
    </div>
  );
}

export function Button({
  primary = false,
  className = "",
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { primary?: boolean }) {
  const look = primary
    ? "border-transparent bg-[#1b64be] text-white hover:bg-[#2370cd]"
    : "border-line bg-raised hover:border-muted";
  return (
    <button
      type="button"
      className={`rounded border px-3 py-1.5 font-medium disabled:cursor-not-allowed disabled:opacity-45 ${look} ${className}`}
      {...rest}
    />
  );
}

export const inputClass = "w-full rounded border border-line bg-page px-2 py-1.5";

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs text-muted">{label}</span>
      {children}
    </label>
  );
}

export function PageTitle({ children, note }: { children: ReactNode; note?: string }) {
  return (
    <div className="mb-4">
      <h1 className="text-xl font-semibold">{children}</h1>
      {note && <p className="text-muted">{note}</p>}
    </div>
  );
}

export function StateBadge({ colour, symbol, label }: { colour: string; symbol: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span
        className="grid h-4 w-4 place-items-center rounded-full text-[10px] font-bold"
        style={{ background: colour, color: colour === "var(--warning)" ? "#0b0b0b" : "#fff" }}
        aria-hidden="true"
      >
        {symbol}
      </span>
      {label}
    </span>
  );
}
