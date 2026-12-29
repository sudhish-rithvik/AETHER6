// Sequential blue ramp. The step that means "low" is the one closest to the background.
const RAMP = ["#0e3d7e", "#1757ac", "#2370cd", "#338ced", "#6aabf1", "#9dc8f7", "#cce3fd"];

export const SINR_RANGE: [number, number] = [-5, 25];

export function rampColours(dark: boolean): string[] {
  return dark ? RAMP : [...RAMP].reverse();
}

export function sinrColour(value: number, dark: boolean): string {
  const [low, high] = SINR_RANGE;
  const position = Math.min(Math.max((value - low) / (high - low), 0), 1);
  const ramp = rampColours(dark);
  return ramp[Math.min(Math.floor(position * ramp.length), ramp.length - 1)]!;
}
