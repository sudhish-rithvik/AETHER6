import { beforeEach, describe, expect, it } from "vitest";
import { describeError } from "./services/api";
import { activeEvents, clock, describeLog, number, percent } from "./services/format";
import { useNetwork } from "./stores/network";
import type { Frame, LogEntry, NetworkRow } from "./types/api";
import { signed, verdict } from "./visualization/Intervals";
import { sinrColour } from "./visualization/scale";
import { clampView, zoomAt } from "./visualization/view";

const log = (type: string, detail: string, target = "BS-001"): LogEntry => ({
  time_s: 0,
  type,
  target,
  detail,
});

describe("formatting", () => {
  it("never shows a missing value as zero", () => {
    expect([number(null), percent(undefined), number(0), percent(0)]).toEqual(["–", "–", "0", "0.0%"]);
  });
  it("formats simulated time", () => {
    expect([clock(5.9), clock(65), clock(3661)]).toEqual(["00:05", "01:05", "01:01:01"]);
  });
  it("describes log entries", () => {
    expect(describeLog(log("event_started", "bs_failure"))).toBe("Station failure started");
    expect(describeLog(log("bs_failed", "bs_failure"))).toBe("Station failed");
    expect(describeLog(log("tx_power_set", "40 dBm"))).toBe("Transmit power set: 40 dBm");
  });
  it("reads validation problems", () => {
    expect(describeError([{ loc: ["body", "seed"], msg: "too small" }], 422)).toBe("seed: too small");
  });
});

it("tracks overlapping events separately", () => {
  const events = [
    log("event_started", "bs_failure"),
    log("event_started", "bs_failure"),
    log("event_started", "interference", ""),
    log("event_ended", "bs_failure"),
  ];
  expect(activeEvents(events).map((e) => e.detail)).toEqual(["bs_failure", "interference"]);
});

describe("map view", () => {
  it("keeps the point under the pointer in place while zooming", () => {
    const next = zoomAt({ x: 100, y: 200, width: 500 }, 2, 0.5, 0.25, 1000, 1);
    expect(next.width).toBe(250);
    expect(next.x + next.width * 0.5).toBe(100 + 500 * 0.5);
    expect(next.y + next.width * 0.25).toBe(200 + 500 * 0.25);
  });
  it("stays inside the area", () => {
    expect(clampView({ x: -50, y: 900, width: 400 }, 1000, 0.5)).toEqual({ x: 0, y: 300, width: 400 });
    expect(zoomAt({ x: 0, y: 0, width: 1000 }, 0.1, 0.5, 0.5, 1000, 1).width).toBe(1000);
  });
});

it("maps signal quality monotonically and clamps outliers", () => {
  expect(sinrColour(-40, true)).toBe(sinrColour(-5, true));
  expect(sinrColour(90, true)).toBe(sinrColour(25, true));
  expect(sinrColour(-5, true)).toBe(sinrColour(25, false));
});

describe("live data", () => {
  const row = (t: number) => ({ timestamp_s: t }) as NetworkRow;
  const frame = (run_id: string) =>
    ({ simulation: { run_id }, base_stations: [], devices: null }) as unknown as Frame;
  beforeEach(() => useNetwork.setState(useNetwork.getInitialState(), true));

  it("drops the previous run whichever stream reports the new one first", () => {
    const store = useNetwork.getState();
    store.applyFrame(frame("a"));
    store.applyRows("a", [row(1), row(2)]);
    store.applyRows("b", [row(1)]);
    expect(useNetwork.getState().rows).toHaveLength(1);
    store.applyFrame(frame("b"));
    expect(useNetwork.getState().rows).toHaveLength(1);
    store.applyFrame(frame("c"));
    expect(useNetwork.getState().rows).toHaveLength(0);
  });
  it("keeps a bounded history", () => {
    useNetwork.getState().applyRows("a", Array.from({ length: 5000 }, (_, i) => row(i)));
    expect(useNetwork.getState().rows).toHaveLength(3600);
    expect(useNetwork.getState().rows.at(-1)?.timestamp_s).toBe(4999);
  });
});

describe("experiment results", () => {
  const d = { mean: 2, low: 1, high: 3, n: 8, p: 0.001, p_adjusted: 0.01 };
  it("needs significance after the correction, and knows which direction is good", () => {
    expect(verdict(d, 1)).toBe("better");
    expect(verdict(d, -1)).toBe("worse");
    expect(verdict({ ...d, p_adjusted: 0.05 }, 1)).toBe("unclear");
  });
  it("shows the sign of a difference", () => {
    expect([signed(1.234, 2), signed(-3, 0), signed(0, 0)]).toEqual(["+1.23", "-3", "0"]);
  });
});
