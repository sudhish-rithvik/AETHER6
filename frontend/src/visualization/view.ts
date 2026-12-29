/** Map viewport: which part of the simulated area is visible, in metres. */
export interface View {
  x: number;
  y: number;
  width: number;
}

export const MAX_ZOOM = 12;

export function fullView(width: number): View {
  return { x: 0, y: 0, width };
}

/** Keep the view inside the area. `aspect` is the height of the area divided by its width. */
export function clampView(view: View, areaWidth: number, aspect: number): View {
  const width = Math.min(Math.max(view.width, areaWidth / MAX_ZOOM), areaWidth);
  const limit = (value: number, room: number) => Math.min(Math.max(value, 0), room);
  return {
    width,
    x: limit(view.x, areaWidth - width),
    y: limit(view.y, (areaWidth - width) * aspect),
  };
}

/** Zoom by `factor` while the point at the given fractions of the view stays in place. */
export function zoomAt(
  view: View,
  factor: number,
  fx: number,
  fy: number,
  areaWidth: number,
  aspect: number,
): View {
  const width = Math.min(Math.max(view.width / factor, areaWidth / MAX_ZOOM), areaWidth);
  const change = view.width - width;
  return clampView(
    { width, x: view.x + change * fx, y: view.y + change * aspect * fy },
    areaWidth,
    aspect,
  );
}
