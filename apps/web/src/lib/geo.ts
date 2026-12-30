import type { Geometry, Position } from "geojson";
import type { Bounds, Dataset, Layer, Position3, Survey } from "./types";

export function positions(g: Geometry): Position[] {
  if (g.type === "GeometryCollection") return g.geometries.flatMap(positions);
  const flat = (c: unknown): Position[] => (typeof (c as number[])[0] === "number" ? [c as Position] : (c as unknown[]).flatMap(flat));
  return (g.coordinates as unknown[]).length ? flat(g.coordinates) : [];
}

export function boundsOf(geometries: Geometry[], pad = 25): Bounds | null {
  const all = geometries.flatMap(positions);
  if (!all.length) return null;
  const b: Bounds = [Infinity, Infinity, Infinity, -Infinity, -Infinity, -Infinity];
  for (const p of all)
    for (let i = 0; i < 3; i++) {
      const v = p[i] ?? 0;
      b[i] = Math.min(b[i]!, v);
      b[i + 3] = Math.max(b[i + 3]!, v);
    }
  const dLat = pad / 111320;
  const dLon = dLat / Math.max(0.01, Math.cos((b[1] * Math.PI) / 180));
  return [b[0] - dLon, b[1] - dLat, b[2], b[3] + dLon, b[4] + dLat, b[5]];
}

export const merge = (list: Bounds[]): Bounds | null =>
  list.length
    ? (list.reduce((a, b) => a.map((v, i) => (i < 3 ? Math.min(v, b[i]!) : Math.max(v, b[i]!))) as Bounds) as Bounds)
    : null;

export const toLine = (p: Position3[]): Geometry => ({ type: "LineString", coordinates: p });
export const toPolygon = (p: Position3[]): Geometry => ({ type: "Polygon", coordinates: [[...p, p[0]!]] });
export const toPoint = (p: Position3): Geometry => ({ type: "Point", coordinates: p });

/** Layers to show: switched on, ready, and belonging to the chosen survey (or to none). */
export function shownLayers(layers: Layer[], datasets: Dataset[], survey: string | null, compare: { before: string; after: string } | null) {
  const byId = new Map(datasets.map((d) => [d.id, d]));
  return layers.flatMap((layer) => {
    const dataset = layer.dataset_id ? byId.get(layer.dataset_id) : undefined;
    if (!dataset || dataset.status !== "ready") return [];
    const side = compare?.before === dataset.id ? "before" : compare?.after === dataset.id ? "after" : null;
    const current = !survey || !dataset.survey_id || dataset.survey_id === survey;
    return side || (layer.visible && current && !(compare && dataset.kind === "pointcloud")) ? [{ layer, dataset, side }] : [];
  });
}

export const sortSurveys = (s: Survey[]) => [...s].sort((a, b) => a.captured_on.localeCompare(b.captured_on));

/** ASPRS LAS classification names and display colours. */
export const LAS_CLASSES: Record<number, [string, string]> = {
  0: ["Never classified", "#9aa3ab"],
  1: ["Unclassified", "#b3bac0"],
  2: ["Ground", "#a8794a"],
  3: ["Low vegetation", "#b5d16f"],
  4: ["Medium vegetation", "#76b04a"],
  5: ["High vegetation", "#3a7d34"],
  6: ["Building", "#d4604a"],
  7: ["Low point (noise)", "#e23fd0"],
  8: ["Model key point", "#c8a92b"],
  9: ["Water", "#3f86d6"],
  10: ["Rail", "#6c5a8c"],
  11: ["Road surface", "#5e666d"],
  13: ["Wire guard", "#d9c04a"],
  14: ["Wire conductor", "#f0d948"],
  15: ["Transmission tower", "#2b6f8f"],
  17: ["Bridge deck", "#8c6d4f"],
  18: ["High noise", "#e23fd0"],
};
export const className = (c: number) => LAS_CLASSES[c]?.[0] ?? `Class ${c}`;
export const classColor = (c: number) => LAS_CLASSES[c]?.[1] ?? `hsl(${(c * 47) % 360} 55% 55%)`;

export const CONDITION_COLOR: Record<string, string> = {
  unknown: "#8b949b",
  good: "#2e8b57",
  fair: "#c9a227",
  poor: "#d9702b",
  critical: "#c0302b",
};
