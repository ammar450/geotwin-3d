import type * as CesiumModule from "cesium";
import type { Geometry } from "geojson";
import { classColor } from "@/lib/geo";
import type { Bounds, Dataset, Layer } from "@/lib/types";

export type Cesium = typeof CesiumModule;
let loading: Promise<Cesium> | null = null;

/** Loads the prebuilt library once, on demand. Workers and assets come from the same folder. */
export function loadCesium(): Promise<Cesium> {
  loading ??= new Promise((resolve, reject) => {
    const w = window as unknown as { Cesium?: Cesium; CESIUM_BASE_URL?: string };
    w.CESIUM_BASE_URL = "/cesium/";
    const s = document.createElement("script");
    s.src = "/cesium/Cesium.js";
    s.async = true;
    s.onload = () => (w.Cesium ? resolve(w.Cesium) : reject(new Error("The 3D library did not start")));
    s.onerror = () => {
      loading = null;
      reject(new Error("The 3D library could not be loaded"));
    };
    document.head.append(s);
  });
  return loading;
}

const quote = (s: string) => `'${s.replace(/\\/g, "\\\\").replace(/'/g, "\\'")}'`;
const RAMP = ["#30478f", "#2a8a8c", "#7fbf5a", "#f3dc4e"];

/** Colour ramp as a 3D Tiles style expression, evaluated on the GPU for each point. */
export function ramp(property: string, lo: number, hi: number, stops = RAMP): string {
  const span = Math.max(hi - lo, 1e-6);
  const n = stops.length - 1;
  let e = `color('${stops[0]}')`;
  for (let i = 0; i < n; i++) e = `mix(${e}, color('${stops[i + 1]}'), clamp((\${${property}} - ${lo}) / ${span} * ${n}.0 - ${i}.0, 0.0, 1.0))`;
  return e;
}

export function cloudStyle(dataset: Dataset, layer: Layer): Record<string, unknown> {
  const { color_by, hidden_classes = [] } = layer.style;
  const by = color_by ?? (dataset.meta.has_rgb ? "rgb" : "Elevation");
  const b = dataset.render.bounds;
  let color: unknown;
  if (by === "Classification") {
    const present = Object.keys(dataset.meta.classes ?? {}).map(Number);
    color = {
      conditions: [
        ...present.map((c) => [`\${Classification} === ${c}`, `color('${toHex(classColor(c))}', ${layer.opacity})`]),
        ["true", `color('#b3bac0', ${layer.opacity})`],
      ],
    };
  } else {
    const base =
      by === "rgb" && dataset.meta.has_rgb
        ? "${COLOR}"
        : by === "Intensity"
          ? ramp("Intensity", 0, 65535, ["#111111", "#ffffff"])
          : by === "Elevation" && b
            ? ramp("Elevation", b[2], b[5])
            : "color('#cfd6da')";
    color = layer.opacity < 1 ? `${base} * color('#ffffff', ${layer.opacity})` : base;
  }
  return {
    color,
    ...(hidden_classes.length ? { show: hidden_classes.map((c) => `\${Classification} !== ${c}`).join(" && ") } : {}),
  };
}

function toHex(css: string): string {
  const m = /^hsl\((\d+) (\d+)% (\d+)%\)$/.exec(css);
  if (!m) return css;
  const [h, s, l] = [Number(m[1]), Number(m[2]) / 100, Number(m[3]) / 100];
  const f = (n: number) => {
    const k = (n + h / 30) % 12;
    const v = l - s * Math.min(l, 1 - l) * Math.max(-1, Math.min(k - 3, 9 - k, 1));
    return Math.round(v * 255).toString(16).padStart(2, "0");
  };
  return `#${f(0)}${f(8)}${f(4)}`;
}

/** `colors` maps part ids to a colour, for example the condition of the asset they belong to. */
export function modelStyle(layer: Layer, selected: string | null, colors: [string, string][] = []): Record<string, unknown> {
  const plain = `color('#ffffff', ${layer.opacity})`;
  const is = (id: string) => `\${id} === ${quote(id)}`;
  const rules = [...(selected ? [[is(selected), "color('#ffb020')"]] : []), ...colors.map(([id, c]) => [is(id), `color('${c}', ${layer.opacity})`])];
  const hidden = layer.style.hidden_parts ?? [];
  return {
    color: rules.length ? { conditions: [...rules, ["true", plain]] } : plain,
    ...(hidden.length ? { show: hidden.map((id) => `\${id} !== ${quote(id)}`).join(" && ") } : {}),
  };
}

/** Diverging colours: unchanged points stay grey, so real change stands out. */
export function deviationStyle(range: [number, number], threshold: number): Record<string, unknown> {
  const hi = range[1];
  return {
    color: {
      conditions: [
        ["${ChangeClass} === 3", "color('#5c6670')"],
        ["${ChangeClass} === 2", "color('#8d5bd6')"],
        [`abs(\${Deviation}) <= ${threshold}`, "color('#c4cbcf')"],
        ["${Deviation} < 0", ramp("Deviation", -hi, -threshold, ["#1d4fbf", "#9cc3ee"])],
        ["true", ramp("Deviation", threshold, hi, ["#f5b98f", "#b3261e"])],
      ],
    },
    pointSize: "4",
  };
}

export function sphereOf(C: Cesium, b: Bounds) {
  const corners = [0, 3].flatMap((x) => [1, 4].flatMap((y) => [2, 5].map((z) => C.Cartesian3.fromDegrees(b[x]!, b[y]!, b[z]!))));
  const s = C.BoundingSphere.fromPoints(corners);
  s.radius = Math.max(s.radius, 5);
  return s;
}

export interface Look {
  color: string;
  outline?: string;
  size?: number;
  width?: number;
  fill?: number;
}

/** Adds a geometry to the scene. Heights are taken as they are: nothing is draped on terrain. */
export function addGeometry(
  C: Cesium,
  points: CesiumModule.PointPrimitiveCollection,
  source: CesiumModule.CustomDataSource,
  id: string,
  g: Geometry,
  look: Look,
): void {
  const color = C.Color.fromCssColorString(look.color);
  const at = (p: number[]) => C.Cartesian3.fromDegrees(p[0]!, p[1]!, p[2] ?? 0);
  const line = (c: number[][]) =>
    source.entities.add({
      name: id,
      polyline: { positions: c.map(at), width: look.width ?? 3, material: color, arcType: C.ArcType.NONE, depthFailMaterial: color.withAlpha(0.35) },
    });
  const area = (rings: number[][][]) => {
    const [outer, ...holes] = rings;
    if (!outer) return;
    source.entities.add({
      name: id,
      polygon: {
        hierarchy: new C.PolygonHierarchy(outer.map(at), holes.map((h) => new C.PolygonHierarchy(h.map(at)))),
        perPositionHeight: true,
        material: color.withAlpha(look.fill ?? 0.3),
      },
    });
    rings.forEach(line);
  };
  switch (g.type) {
    case "Point":
    case "MultiPoint":
      for (const p of g.type === "Point" ? [g.coordinates] : g.coordinates)
        points.add({
          position: at(p),
          id,
          color,
          pixelSize: look.size ?? 9,
          outlineColor: C.Color.fromCssColorString(look.outline ?? "#ffffff"),
          outlineWidth: 2,
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        });
      break;
    case "LineString":
      line(g.coordinates);
      break;
    case "MultiLineString":
      g.coordinates.forEach(line);
      break;
    case "Polygon":
      area(g.coordinates);
      break;
    case "MultiPolygon":
      g.coordinates.forEach(area);
      break;
    case "GeometryCollection":
      for (const x of g.geometries) addGeometry(C, points, source, id, x, look);
  }
}
