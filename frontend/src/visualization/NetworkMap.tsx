import { useEffect, useRef, useState } from "react";
import { api } from "../services/api";
import { percent } from "../services/format";
import { useTheme } from "../stores/theme";
import { useNetwork } from "../stores/network";
import type { Coverage, Station } from "../types/api";
import { sinrColour } from "./scale";
import { clampView, fullView, type View, zoomAt } from "./view";

export interface Layers {
  signal: boolean;
  borders: boolean;
  links: boolean;
  devices: boolean;
}

interface Props {
  layers: Layers;
  selected?: string | null;
  onSelect?: (id: string) => void;
  compact?: boolean;
}

const COVERAGE_REFRESH_MS = 2000;

export function stationLook(station: Station): { colour: string; symbol: string; label: string } {
  if (station.state === "failed") return { colour: "var(--critical)", symbol: "✕", label: "Failed" };
  if (station.state === "sleeping") return { colour: "var(--muted)", symbol: "z", label: "Asleep" };
  if (station.state === "waking") return { colour: "var(--warning)", symbol: "…", label: "Waking" };
  if (station.resource_utilisation >= 0.9)
    return { colour: "var(--warning)", symbol: "!", label: "Congested" };
  return { colour: "var(--good)", symbol: "", label: "Healthy" };
}

function useCoverage(enabled: boolean): Coverage | null {
  const runId = useNetwork((s) => s.simulation?.run_id);
  const live = useNetwork((s) => s.simulation?.status === "running");
  const [coverage, setCoverage] = useState<Coverage | null>(null);
  useEffect(() => {
    if (!enabled || !runId) return;
    let cancelled = false;
    let timer = 0;
    const load = async () => {
      try {
        const next = await api.coverage();
        if (!cancelled) setCoverage(next);
      } catch {
        // The connection indicator already tells the user; keep the last map
      }
      if (!cancelled && live) timer = window.setTimeout(load, COVERAGE_REFRESH_MS);
    };
    void load();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [enabled, runId, live]);
  return enabled ? coverage : null;
}

export function NetworkMap({ layers, selected, onSelect, compact = false }: Props) {
  const topology = useNetwork((s) => s.topology);
  const stations = useNetwork((s) => s.stations);
  const devices = useNetwork((s) => s.devices);
  const dark = useTheme((s) => s.theme) === "dark";
  const coverage = useCoverage(layers.signal || layers.borders);
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const drag = useRef<{ x: number; y: number; view: View } | null>(null);
  const [size, setSize] = useState(0);
  const areaWidth = topology?.width_m ?? 1000;
  const aspect = topology ? topology.height_m / topology.width_m : 1;
  const [chosenView, setView] = useState<View>(fullView(areaWidth));
  const view = clampView(chosenView, areaWidth, aspect);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => setSize(entry!.contentRect.width));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const element = box.current;
    if (!element || compact) return;
    // React registers wheel listeners as passive, which could not stop the page from scrolling
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const rect = element.getBoundingClientRect();
      const fx = (event.clientX - rect.left) / rect.width;
      const fy = 1 - (event.clientY - rect.top) / rect.height;
      const factor = Math.exp(-event.deltaY / 400);
      setView((v) => zoomAt(clampView(v, areaWidth, aspect), factor, fx, fy, areaWidth, aspect));
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  }, [compact, areaWidth, aspect]);

  const scale = size / view.width;
  const height = size * aspect;
  // The y axis of the simulation points up
  const px = (x: number) => (x - view.x) * scale;
  const py = (y: number) => height - (y - view.y) * scale;

  useEffect(() => {
    const element = canvas.current;
    const context = element?.getContext("2d");
    if (!element || !context || !topology || !size) return;
    const ratio = window.devicePixelRatio || 1;
    element.width = Math.round(size * ratio);
    element.height = Math.round(height * ratio);
    context.scale(ratio, ratio);
    const style = getComputedStyle(document.documentElement);
    const colour = (name: string) => style.getPropertyValue(name);

    if (coverage) {
      const w = topology.width_m / coverage.columns;
      const h = topology.height_m / coverage.rows;
      if (layers.signal) {
        coverage.sinr_db.forEach((value, i) => {
          if (value === null) return;
          const column = i % coverage.columns;
          const row = Math.floor(i / coverage.columns);
          context.fillStyle = sinrColour(value, dark);
          context.fillRect(px(column * w), py((row + 1) * h), w * scale + 0.6, h * scale + 0.6);
        });
      }
      if (layers.borders) {
        context.beginPath();
        coverage.server.forEach((server, i) => {
          const column = i % coverage.columns;
          const row = Math.floor(i / coverage.columns);
          if (column + 1 < coverage.columns && coverage.server[i + 1] !== server) {
            context.moveTo(px((column + 1) * w), py(row * h));
            context.lineTo(px((column + 1) * w), py((row + 1) * h));
          }
          if (row + 1 < coverage.rows && coverage.server[i + coverage.columns] !== server) {
            context.moveTo(px(column * w), py((row + 1) * h));
            context.lineTo(px((column + 1) * w), py((row + 1) * h));
          }
        });
        context.strokeStyle = colour("--ink");
        context.globalAlpha = 0.55;
        context.lineWidth = 1;
        context.stroke();
        context.globalAlpha = 1;
      }
    }

    context.fillStyle = colour("--building");
    context.globalAlpha = layers.signal ? 0.55 : 1;
    for (const [x0, y0, x1, y1] of topology.buildings) {
      context.fillRect(px(x0), py(y1), (x1 - x0) * scale, (y1 - y0) * scale);
    }
    context.globalAlpha = 1;
    if (!devices) return;

    if (layers.links) {
      const sites = new Map(topology.base_stations.map((b) => [b.id, b]));
      context.beginPath();
      devices.base_station_id.forEach((id, i) => {
        const site = sites.get(id);
        if (!site) return;
        context.moveTo(px(devices.x_m[i]!), py(devices.y_m[i]!));
        context.lineTo(px(site.x_m), py(site.y_m));
      });
      context.strokeStyle = colour("--muted");
      context.globalAlpha = 0.35;
      context.lineWidth = 1;
      context.stroke();
      context.globalAlpha = 1;
    }
    if (layers.devices) {
      const radius = compact ? 2.5 : 4;
      devices.x_m.forEach((x, i) => {
        const cx = px(x);
        const cy = py(devices.y_m[i]!);
        const served = devices.service_available[i];
        context.beginPath();
        if (devices.priority[i] === 0) {
          const r = radius * 1.6;
          context.moveTo(cx, cy - r);
          context.lineTo(cx + r, cy);
          context.lineTo(cx, cy + r);
          context.lineTo(cx - r, cy);
          context.closePath();
        } else {
          context.arc(cx, cy, radius, 0, 2 * Math.PI);
        }
        context.fillStyle = served ? colour("--ink") : colour("--surface");
        context.strokeStyle = served ? colour("--surface") : colour("--critical");
        context.lineWidth = served ? 1.5 : 2;
        context.fill();
        context.stroke();
      });
    }
  });

  const live = new Map(stations.map((s) => [s.base_station_id, s]));
  const radius = compact ? 9 : 15;

  return (
    <div
      ref={box}
      className={`relative w-full overflow-hidden rounded bg-page ${compact ? "" : "cursor-grab touch-none active:cursor-grabbing"}`}
      style={{ aspectRatio: 1 / aspect }}
      onPointerDown={(e) => {
        if (compact || e.button !== 0) return;
        drag.current = { x: e.clientX, y: e.clientY, view };
      }}
      onPointerMove={(e) => {
        if (!drag.current) return;
        if (!(e.buttons & 1)) {
          drag.current = null;
          return;
        }
        const { x, y, view: from } = drag.current;
        setView({
          ...from,
          x: from.x - (e.clientX - x) / scale,
          y: from.y + (e.clientY - y) / scale,
        });
      }}
      onPointerUp={() => {
        drag.current = null;
      }}
    >
      <canvas ref={canvas} className="absolute inset-0 h-full w-full" aria-hidden="true" />
      <svg className="absolute inset-0 h-full w-full" role="group" aria-label="Base stations">
        {topology?.base_stations.map((site) => {
          const station = live.get(site.id);
          const look = station
            ? stationLook(station)
            : { colour: "var(--muted)", symbol: "", label: "Not started" };
          const load = station?.state === "active" ? station.resource_utilisation : 0;
          const r = site.cell_type === "small" ? radius * 0.75 : radius;
          const ring = 2 * Math.PI * (r - 2);
          const name = `${site.id}, ${look.label}, load ${percent(load, 0)}`;
          return (
            <g
              key={site.id}
              transform={`translate(${px(site.x_m)} ${py(site.y_m)})`}
              {...(onSelect && {
                role: "button",
                tabIndex: 0,
                "aria-label": name,
                "aria-pressed": selected === site.id,
                className: "cursor-pointer",
                onClick: () => onSelect(site.id),
                onKeyDown: (e: React.KeyboardEvent) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelect(site.id);
                  }
                },
              })}
            >
              <title>{name}</title>
              {selected === site.id && (
                <circle r={r + 5} fill="none" stroke="var(--ink)" strokeWidth={3} />
              )}
              <circle r={r + 1.5} fill="var(--surface)" />
              <circle r={r - 2} fill="none" stroke="var(--line)" strokeWidth={4} />
              <circle
                r={r - 2}
                fill="none"
                stroke={look.colour}
                strokeWidth={4}
                strokeDasharray={`${load * ring} ${ring}`}
                transform="rotate(-90)"
              />
              <circle r={r * 0.45} fill={look.colour} />
              {look.symbol && (
                <text
                  textAnchor="middle"
                  dominantBaseline="central"
                  fontSize={r * 0.8}
                  fontWeight={700}
                  fill={look.colour === "var(--warning)" ? "#0b0b0b" : "#ffffff"}
                >
                  {look.symbol}
                </text>
              )}
              {!compact && (
                <text
                  y={r + 14}
                  textAnchor="middle"
                  fontSize={12}
                  fontWeight={600}
                  fill="var(--ink)"
                  stroke="var(--surface)"
                  strokeWidth={3.5}
                  paintOrder="stroke"
                >
                  {site.id}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      {!compact && (
        <div className="absolute right-2 top-2 flex flex-col gap-1">
          {(
            [
              ["+", "Zoom in", () => setView(zoomAt(view, 1.5, 0.5, 0.5, areaWidth, aspect))],
              ["−", "Zoom out", () => setView(zoomAt(view, 1 / 1.5, 0.5, 0.5, areaWidth, aspect))],
              ["⤢", "Reset view", () => setView(fullView(areaWidth))],
            ] as const
          ).map(([symbol, label, action]) => (
            <button
              key={label}
              type="button"
              aria-label={label}
              title={label}
              onClick={action}
              onPointerDown={(e) => e.stopPropagation()}
              className="h-8 w-8 rounded border border-line bg-surface text-base hover:bg-raised"
            >
              {symbol}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
