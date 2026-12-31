import { VectorTile, type VectorTileFeature } from "@mapbox/vector-tile";
import { namedFlavor } from "@protomaps/basemaps";
import type * as CesiumModule from "cesium";
import { PbfReader } from "pbf";
import { PMTiles } from "pmtiles";
import type { Basemap } from "@/lib/render";
import type { Cesium } from "./cesium";

const SIZE = 512;
type Paint = (g: CanvasRenderingContext2D, f: VectorTileFeature) => void;

/** One archive per address: its directory is read once and shared by both views. */
const archives = new Map<string, PMTiles>();
export function archive(url: string): PMTiles {
  const full = new URL(url, location.origin).href;
  let a = archives.get(full);
  if (!a) archives.set(full, (a = new PMTiles(full)));
  return a;
}

/** Draws the offline street map for the globe, which only accepts images. Names appear on the 2D map. */
export function streetImagery(C: Cesium, b: Basemap): CesiumModule.ImageryProvider {
  const c = namedFlavor(b.theme ?? "light");
  const source = archive(b.url);
  const scheme = new C.WebMercatorTilingScheme();
  const land: Record<string, string> = {
    park: c.park_a, garden: c.park_a, playground: c.park_a, golf_course: c.park_a, pitch: c.park_b, forest: c.wood_a, wood: c.wood_a, grass: c.park_b, meadow: c.park_b,
    cemetery: c.park_b, hospital: c.hospital, industrial: c.industrial, school: c.school, university: c.school, college: c.school, pedestrian: c.pedestrian, beach: c.beach, sand: c.sand, zoo: c.zoo, military: c.military,
  };
  const width: Record<string, number> = { highway: 5, major_road: 4, minor_road: 2.2, path: 0.8, rail: 0.9, other: 1 };
  const road: Record<string, string> = { highway: c.highway, major_road: c.major, minor_road: c.minor_a, path: c.other, rail: c.railway, other: c.other };
  const area = (color: string | undefined): Paint => (g) => {
    if (!color) return;
    g.fillStyle = color;
    g.fill("evenodd");
  };
  const draw = (g: CanvasRenderingContext2D, tile: VectorTile, z: number, k: number, dx: number, dy: number) => {
    const run = (name: string, type: number, paint: Paint) => {
      const layer = tile.layers[name];
      if (!layer) return;
      const s = (SIZE * k) / layer.extent;
      for (let i = 0; i < layer.length; i++) {
        const f = layer.feature(i);
        if (f.type !== type) continue;
        g.beginPath();
        for (const ring of f.loadGeometry()) ring.forEach((p, n) => (n ? g.lineTo(p.x * s - dx, p.y * s - dy) : g.moveTo(p.x * s - dx, p.y * s - dy)));
        paint(g, f);
      }
    };
    g.fillStyle = c.background;
    g.fillRect(0, 0, SIZE, SIZE);
    run("earth", 3, area(c.earth));
    run("landuse", 3, (g2, f) => area(land[String(f.properties.kind)])(g2, f));
    run("water", 3, area(c.water));
    const grow = Math.max(0.5, 1.45 ** (z - 13));
    g.lineCap = g.lineJoin = "round";
    for (const casing of [true, false])
      run("roads", 2, (g2, f) => {
        const kind = String(f.properties.kind);
        g2.lineWidth = (width[kind] ?? 1) * grow + (casing ? 1.6 : 0);
        g2.strokeStyle = casing ? c.minor_casing : (road[kind] ?? c.other);
        if (!casing || width[kind]! > 2) g2.stroke();
      });
    run("buildings", 3, area(c.buildings));
  };
  const provider = {
    tilingScheme: scheme,
    rectangle: b.bounds ? C.Rectangle.fromDegrees(...b.bounds) : scheme.rectangle,
    tileWidth: SIZE,
    tileHeight: SIZE,
    minimumLevel: 0,
    maximumLevel: b.max_zoom + 3,
    tileDiscardPolicy: undefined,
    errorEvent: new C.Event(),
    credit: new C.Credit(b.attribution, true),
    proxy: undefined,
    hasAlphaChannel: false,
    getTileCredits: () => [],
    pickFeatures: () => undefined,
    async requestImage(x: number, y: number, level: number) {
      const up = Math.max(0, level - b.max_zoom);
      const k = 2 ** up;
      const found = await source.getZxy(level - up, Math.floor(x / k), Math.floor(y / k));
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = SIZE;
      const tile = found ? new VectorTile(new PbfReader(new Uint8Array(found.data))) : ({ layers: {} } as VectorTile);
      draw(canvas.getContext("2d")!, tile, level, k, (x % k) * SIZE, (y % k) * SIZE);
      return canvas;
    },
  };
  return provider as unknown as CesiumModule.ImageryProvider;
}
