/** Conversion between a 2D web map view and a 3D camera looking at the same ground point. */
export interface View {
  lon: number;
  lat: number;
  /** Distance from the camera to the point it looks at, in metres. */
  range: number;
  heading: number;
  /** 0 looks straight down, 90 looks at the horizon. */
  tilt: number;
}

const EQUATOR = 40075016.686;

export const metresPerPixel = (lat: number, zoom: number) => (EQUATOR * Math.cos((lat * Math.PI) / 180)) / (512 * 2 ** zoom);

export function zoomToRange(zoom: number, lat: number, heightPx: number, fovy: number): number {
  return (metresPerPixel(lat, zoom) * heightPx) / (2 * Math.tan(fovy / 2));
}

export function rangeToZoom(range: number, lat: number, heightPx: number, fovy: number): number {
  const mpp = (2 * range * Math.tan(fovy / 2)) / heightPx;
  return Math.log2((EQUATOR * Math.cos((lat * Math.PI) / 180)) / (512 * mpp));
}

/** True if moving from a to b would be visible. Stops the two views from chasing each other. */
export function differs(a: View | null, b: View): boolean {
  if (!a) return true;
  const metres = Math.hypot((a.lon - b.lon) * Math.cos((b.lat * Math.PI) / 180), a.lat - b.lat) * 111320;
  const turn = Math.abs(((a.heading - b.heading + 540) % 360) - 180);
  return metres > b.range * 0.002 || Math.abs(Math.log(a.range / b.range)) > 0.005 || turn > 0.2;
}
