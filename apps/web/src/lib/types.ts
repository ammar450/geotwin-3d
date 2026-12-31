import type { FeatureCollection, Geometry } from "geojson";

export type Role = "viewer" | "inspector" | "editor" | "admin" | "owner";
export const ROLES: Role[] = ["viewer", "inspector", "editor", "admin", "owner"];
export const can = (role: Role | null | undefined, min: Role) => !!role && ROLES.indexOf(role) >= ROLES.indexOf(min);

export interface Me {
  id: string;
  email: string;
  name: string;
  organizations: { id: string; name: string; role: Role }[];
}

export interface Project {
  id: string;
  org_id: string;
  name: string;
  description: string;
  metric_epsg: number | null;
  metric_crs: { epsg: number; name: string } | null;
  vertical_datum: string;
  restricted: boolean;
  role: Role;
}

export type Bounds = [number, number, number, number, number, number];

export interface CrsInfo {
  name: string;
  epsg: number | null;
  projected: boolean;
  horizontal_unit: string | null;
  vertical: string | null;
}

export interface Dataset {
  id: string;
  name: string;
  kind: "pointcloud" | "mesh" | "vector" | "raster" | "tiles3d" | "imagery" | "splat";
  format: string;
  status: "pending" | "processing" | "ready" | "needs_crs" | "failed" | "cancelled";
  error: string | null;
  version: number;
  survey_id: string | null;
  license: string;
  attribution: string;
  synthetic: boolean;
  capabilities: string[];
  size_bytes: number;
  crs: CrsInfo | null;
  crs_origin: "none" | "file" | "user";
  vertical_datum: string;
  vertical_offset_m: number;
  transform: number[][] | null;
  render: { tileset?: string; bounds?: Bounds | null; placement_error_m?: number; properties?: string[]; max_zoom?: number };
  meta: {
    points?: number;
    bounds?: Bounds | null;
    classes?: Record<string, number>;
    has_rgb?: boolean;
    warnings?: string[];
    crs_suggestion?: string | null;
    role?: "dem" | "image";
    pickable_components?: boolean;
    /** The mesh carries photo textures. */
    textured?: boolean;
    /** Ground size of one texture pixel in metres. */
    texel_m?: number;
    splats?: number;
    resolution?: [number, number];
    features?: number;
    [key: string]: unknown;
  };
  filename?: string;
  sha256?: string;
  provenance?: Record<string, unknown>[];
  versions?: { number: number; filename: string; sha256: string; created_at: string }[];
}

export interface Layer {
  id: string;
  dataset_id: string | null;
  name: string;
  visible: boolean;
  opacity: number;
  position: number;
  style: LayerStyle;
}

export interface LayerStyle {
  color_by?: "rgb" | "Elevation" | "Intensity" | "Classification" | "plain";
  point_size?: number;
  hidden_classes?: number[];
  hillshade?: boolean;
  /** The heights include roofs and trees, so they are not used as ground automatically. */
  surface_model?: boolean;
  by_condition?: boolean;
  /** Lay the orthophoto of the project over the model from above. */
  drape?: boolean;
  hidden_parts?: string[];
}

export interface FieldDef {
  key: string;
  label: string;
  type: "text" | "number" | "boolean" | "date" | "choice";
  unit?: string | null;
  required?: boolean;
  options?: string[];
  min?: number | null;
  max?: number | null;
}

export interface AssetType {
  id: string;
  name: string;
  color: string;
  fields: FieldDef[];
}

export type Condition = "unknown" | "good" | "fair" | "poor" | "critical";
export const CONDITIONS: Condition[] = ["unknown", "good", "fair", "poor", "critical"];
export type Severity = "low" | "medium" | "high" | "critical";
export const SEVERITIES: Severity[] = ["low", "medium", "high", "critical"];

export interface Asset {
  id: string;
  code: string;
  name: string;
  description: string;
  type_id: string | null;
  parent_id: string | null;
  condition: Condition;
  criticality: "unknown" | "low" | "medium" | "high";
  maintenance_status: string;
  attributes: Record<string, unknown>;
  dataset_id: string | null;
  component_id: string | null;
  next_inspection_on: string | null;
  revision: number;
  geometry: Geometry | null;
  children?: { id: string; code: string; name: string }[];
  relationships?: { id: string; kind: string; direction: "in" | "out"; asset: { id: string; name: string; code: string } }[];
}

export interface Template {
  id: string;
  name: string;
  fields: FieldDef[];
  defect_classes: string[];
  interval_days: number | null;
}

export interface Inspection {
  id: string;
  asset_id: string;
  asset_name?: string;
  template_id: string | null;
  title: string;
  status: string;
  inspected_on: string | null;
  condition: Condition | null;
  notes: string;
  answers: Record<string, unknown>;
  defects?: Defect[];
}

export interface Defect {
  id: string;
  asset_id: string;
  asset_name?: string;
  inspection_id: string | null;
  title: string;
  classification: string;
  severity: Severity;
  status: string;
  description: string;
  dimensions: Record<string, number | string>;
  geometry: Geometry | null;
}

export interface Task {
  id: string;
  asset_id: string;
  asset_name?: string;
  defect_id: string | null;
  assignee_id: string | null;
  title: string;
  description: string;
  priority: Severity;
  status: string;
  due_on: string | null;
  resolution: string;
  overdue: boolean;
}

export interface Survey {
  id: string;
  name: string;
  captured_on: string;
  method: string;
  accuracy_m: number | null;
}

export interface Job {
  id: string;
  kind: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress: number;
  message: string;
  error: string | null;
  dataset_id: string | null;
  result_id?: string | null;
  created_at: string;
}

export interface Series {
  kind: "line" | "scatter" | "histogram";
  x_label: string;
  y_label: string;
  lines?: { name: string; x: number[]; y: (number | null)[] }[];
  edges?: number[];
  counts?: number[];
}

export interface Result {
  id: string;
  tool: string;
  name: string;
  created_at: string;
  params: Record<string, unknown>;
  values: Record<string, unknown>;
  units: Record<string, string>;
  overlay: FeatureCollection | null;
  series: Series | null;
  table: Record<string, unknown>[] | null;
  warnings: string[];
  artifacts: {
    tileset?: { path: string; range: [number, number]; bounds: Bounds; threshold: number };
    raster?: { path: string; range: [number, number]; bounds: [number, number, number, number] };
    applies_to?: string;
    derived_dataset_id?: string;
  };
  provenance: Record<string, unknown>;
}

export interface ResultBrief {
  id: string;
  tool: string;
  name: string;
  created_at: string;
}

export interface Tool {
  key: string;
  label: string;
  description: string;
  interactive: boolean;
  available: boolean;
  capability: string | null;
}

export interface Person {
  id: string;
  name: string;
  email: string;
  role: Role;
}

/** Longitude, latitude (degrees) and height (metres). */
export type Position3 = [number, number, number];
