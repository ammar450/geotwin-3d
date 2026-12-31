import type { Bounds, Dataset } from "./types";

// --- Base maps -----------------------------------------------------------------------------------

export interface Basemap {
  id: string;
  name: string;
  group: "street" | "satellite" | "aerial";
  kind: "raster" | "pmtiles";
  url: string;
  theme?: "light" | "dark";
  tms?: boolean;
  tile_size?: number;
  max_zoom: number;
  /** West, south, east, north in degrees. Without it the map covers the world. */
  bounds?: [number, number, number, number] | null;
  attribution: string;
  own?: boolean;
}

export interface MapConfig {
  basemaps: Basemap[];
  hosts: string[];
  google_key: string | null;
  ion_token: string | null;
}

/** "auto" is an offline street map if one covers the data, else the bundled world map. */
export function pickBasemap(id: string, list: Basemap[], data: Bounds | null): Basemap | null {
  if (id !== "auto") return list.find((b) => b.id === id) ?? null;
  if (!data) return null;
  return list.find((b) => b.kind === "pmtiles" && b.bounds && b.bounds[0] <= data[0] && b.bounds[1] <= data[1] && b.bounds[2] >= data[3] && b.bounds[3] >= data[4]) ?? null;
}

export const cesiumTemplate = (b: Basemap) =>
  b.url.replace("{bbox}", "{westProjected},{southProjected},{eastProjected},{northProjected}").replace("{y}", b.tms ? "{reverseY}" : "{y}");
export const maplibreTemplate = (b: Basemap) => b.url.replace("{bbox}", "{bbox-epsg-3857}");

// --- What a dataset is for the viewer ------------------------------------------------------------

export type Role = "photo" | "elevation" | "model" | "photomesh" | "tiles" | "points" | "splats" | "vector";

export function roleOf(d: Dataset): Role {
  switch (d.kind) {
    case "raster":
      return d.meta.role === "dem" ? "elevation" : "photo";
    case "mesh":
      return d.meta.textured ? "photomesh" : "model";
    case "tiles3d":
      return "tiles";
    case "pointcloud":
      return "points";
    case "splat":
      return "splats";
    default:
      return "vector";
  }
}

// --- Visualization modes -------------------------------------------------------------------------

export type VizMode = "engineering" | "street" | "satellite" | "aerial" | "terrain" | "city" | "mesh" | "points" | "splats";

export interface Viz {
  id: VizMode;
  label: string;
  /** Roles that stay visible, or null for everything that is switched on. */
  show: Role[] | null;
  needs?: Role[];
  missing?: string;
  basemap?: Basemap["group"][];
  sun?: boolean;
}

/** Each mode shows one representation of the ground and one of the buildings, never two. */
export const VIZ: Viz[] = [
  { id: "engineering", label: "Engineering inspection", show: null },
  { id: "street", label: "Street map", show: ["vector"], basemap: ["street"] },
  { id: "satellite", label: "Satellite", show: [], basemap: ["satellite"] },
  { id: "aerial", label: "High-resolution aerial", show: ["photo"], needs: ["photo"], missing: "Needs an orthophoto in this project", basemap: ["aerial", "satellite"] },
  { id: "terrain", label: "Terrain", show: ["elevation"], needs: ["elevation"], missing: "Needs an elevation model in this project", sun: true },
  { id: "city", label: "Semantic 3D city", show: ["model", "photo"], needs: ["model"], missing: "Needs a CityGML, IFC or other untextured model" },
  { id: "mesh", label: "Photorealistic mesh", show: ["photomesh", "tiles", "photo"], needs: ["photomesh", "tiles"], missing: "Needs a textured mesh in this project" },
  { id: "points", label: "Point cloud", show: ["points"], needs: ["points"], missing: "Needs a point cloud in this project" },
  { id: "splats", label: "Gaussian splats", show: ["splats"], needs: ["splats"], missing: "Needs a Gaussian splat file in this project" },
];

export const vizOf = (id: VizMode) => VIZ.find((v) => v.id === id)!;
export const inMode = (d: Dataset, id: VizMode) => vizOf(id).show?.includes(roleOf(d)) ?? true;
export const available = (v: Viz, datasets: Dataset[]) => !v.needs || datasets.some((d) => d.status === "ready" && v.needs!.includes(roleOf(d)));

// --- Quality -------------------------------------------------------------------------------------

export type Quality = "auto" | "performance" | "balanced" | "ultra";

export interface Preset {
  /** Share of CSS pixels, or of the device's real pixels when `native` is set. */
  scale: number;
  native: boolean;
  msaa: number;
  tileError: number;
  groundError: number;
  cacheMb: number;
  points: number;
  shadows: boolean;
  occlusion: boolean;
}

export const PRESETS: Record<Exclude<Quality, "auto">, Preset> = {
  performance: { scale: 0.75, native: false, msaa: 1, tileError: 20, groundError: 3, cacheMb: 128, points: 1_500_000, shadows: false, occlusion: false },
  balanced: { scale: 1, native: false, msaa: 1, tileError: 8, groundError: 2, cacheMb: 256, points: 4_000_000, shadows: false, occlusion: false },
  ultra: { scale: 1, native: true, msaa: 4, tileError: 3, groundError: 1.2, cacheMb: 768, points: 12_000_000, shadows: true, occlusion: true },
};

/** What each choice falls back to when this computer cannot keep up. Both effects cost most of the frame on integrated graphics. */
export const REDUCED: Partial<Record<Quality, Preset>> = {
  auto: PRESETS.performance,
  ultra: { ...PRESETS.ultra, msaa: 1, occlusion: false },
};

export const presetOf = (quality: Quality, slow: boolean): Preset => (slow && REDUCED[quality]) || PRESETS[quality === "auto" ? "balanced" : quality];

/** Keeps the number of points in view below the budget by accepting coarser tiles, and recovers slowly. */
export function budgetError(current: number, wanted: number, points: number, budget: number): number {
  if (points > budget) return Math.min(current * 1.25, 256);
  if (points < budget * 0.6 && current > wanted) return Math.max(current / 1.15, wanted);
  return current;
}
