"use client";

import "maplibre-gl/dist/maplibre-gl.css";
import type { FeatureCollection } from "geojson";
import type { GeoJSONSource, Map as MapLibre, StyleSpecification } from "maplibre-gl";
import { useEffect, useRef, useState } from "react";
import { errorText } from "@/lib/api";
import { differs, rangeToZoom, zoomToRange } from "@/lib/camera";
import { CONDITION_COLOR } from "@/lib/geo";
import { maplibreTemplate } from "@/lib/render";
import { useStore } from "@/lib/store";
import type { Bounds } from "@/lib/types";
import { decode, ROLE_LOOK, useMapData } from "./shared";

/** Same vertical field of view as the 3D camera, so both views show the same extent. */
const FOVY = Math.PI / 3;
const EMPTY: FeatureCollection = { type: "FeatureCollection", features: [] };
const roleMatch = (key: "color" | "size" | "width" | "fill", other: string | number) =>
  ["match", ["get", "role"], ...Object.entries(ROLE_LOOK).flatMap(([k, v]) => [k, v[key] ?? other]), other] as unknown as string;

/** MapLibre knows custom protocols globally, so there is one for all maps. */
let protocol: import("pmtiles").Protocol | null = null;

const base: StyleSpecification = {
  version: 8,
  glyphs: `${typeof location === "undefined" ? "" : location.origin}/basemap/fonts/{fontstack}/{range}.pbf`,
  sources: {
    land: { type: "geojson", data: "/basemap/land.json", attribution: "Natural Earth" },
    outlines: { type: "geojson", data: EMPTY },
    assets: { type: "geojson", data: EMPTY },
    defects: { type: "geojson", data: EMPTY },
    result: { type: "geojson", data: EMPTY },
    drawing: { type: "geojson", data: EMPTY },
  },
  layers: [
    { id: "water", type: "background", paint: { "background-color": "#cfdadd" } },
    { id: "land", type: "fill", source: "land", paint: { "fill-color": "#eceee8" } },
    { id: "borders", type: "line", source: "land", paint: { "line-color": "#b4beb8", "line-width": 0.8 } },
    { id: "outlines-fill", type: "fill", source: "outlines", paint: { "fill-color": "#0f6b5c", "fill-opacity": 0.07 } },
    { id: "outlines", type: "line", source: "outlines", paint: { "line-color": "#0f6b5c", "line-width": 1.5, "line-dasharray": [3, 2] } },
    ...(["result", "drawing", "assets"] as const).flatMap((s): StyleSpecification["layers"] => {
      const color = s === "drawing" ? "#c98a00" : s === "assets" ? (["get", "color"] as unknown as string) : roleMatch("color", "#00b3a4");
      const on = ["boolean", ["get", "selected"], false];
      return [
        { id: `${s}-fill`, type: "fill", source: s, filter: ["==", ["geometry-type"], "Polygon"], paint: { "fill-color": color, "fill-opacity": 0.2 } },
        { id: `${s}-line`, type: "line", source: s, filter: ["!=", ["geometry-type"], "Point"], paint: { "line-color": s === "assets" ? (["case", on, "#ffb020", color] as unknown as string) : color, "line-width": s === "assets" ? 3 : 2.5 } },
        {
          id: `${s}-point`,
          type: "circle",
          source: s,
          filter: ["==", ["geometry-type"], "Point"],
          paint: {
            "circle-color": s === "assets" ? (["case", on, "#ffb020", color] as unknown as string) : color,
            "circle-radius": s === "assets" ? (["case", on, 8, 5] as unknown as number) : 5,
            "circle-stroke-width": 2,
            "circle-stroke-color": s === "assets" ? (["get", "stroke"] as unknown as string) : "#ffffff",
          },
        },
      ];
    }),
    { id: "defects-point", type: "circle", source: "defects", paint: { "circle-color": "#c0302b", "circle-radius": 6, "circle-stroke-width": 2, "circle-stroke-color": "#ffffff" } },
  ],
};

export default function MapView() {
  const host = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<MapLibre | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { base: api, shown, assets: allAssets, defects: allDefects, basemap } = useMapData();
  const { selection, drawing, result, target, view, synced, viz, sun, basemapOpacity } = useStore();
  const world = useStore((s) => s.basemap) !== "none";
  const assets = viz === "engineering" ? allAssets : undefined;
  const defects = viz === "engineering" ? allDefects : undefined;

  useEffect(() => {
    let m: MapLibre | null = null;
    let gone = false;
    void import("maplibre-gl")
      .then((ml) => {
        if (gone || !host.current) return;
        ml.setWorkerUrl(`${location.origin}/cesium/maplibre/maplibre-gl-worker.mjs`);
        m = new ml.Map({ container: host.current, style: base, center: [10, 45], zoom: 2, maxPitch: 0, doubleClickZoom: false, attributionControl: { compact: false } });
        const mm = m;
        mm.addControl(new ml.ScaleControl({ maxWidth: 140 }), "bottom-left");
        mm.on("load", () => {
          (window as unknown as { __geotwin2d?: unknown }).__geotwin2d = mm;
          setMap(mm);
        });
        mm.on("move", (e) => {
          const c = mm.getCenter();
          const v = { lon: c.lng, lat: c.lat, range: zoomToRange(mm.getZoom(), c.lat, mm.getCanvas().clientHeight, FOVY), heading: mm.getBearing(), tilt: 0 };
          // Moves this component made itself carry `sync` and must not be echoed.
          if (!(e as unknown as { sync?: boolean }).sync && differs(useStore.getState().view, v)) useStore.setState({ view: { ...v, source: "2d" } });
        });
        mm.on("mousemove", (e) => useStore.setState({ cursor: [e.lngLat.lng, e.lngLat.lat, NaN] }));
        mm.on("click", (e) => {
          const s = useStore.getState();
          if (s.drawing) return s.addPoint([e.lngLat.lng, e.lngLat.lat, 0]);
          const box: [[number, number], [number, number]] = [[e.point.x - 4, e.point.y - 4], [e.point.x + 4, e.point.y + 4]];
          for (const f of mm.queryRenderedFeatures(box)) {
            const p = f.properties;
            if (f.source === "defects") return s.select({ type: "defect", id: p.id });
            if (f.source === "assets") return s.select({ type: "asset", id: p.id });
            if (f.source.startsWith("ds-")) return s.select(decode(`feature|${f.source.slice(3)}|${p.id}`));
            if (f.source === "outlines") return s.select({ type: "dataset", id: p.id });
          }
          s.select(null);
        });
        mm.on("dblclick", () => useStore.getState().finishDrawing());
        mm.on("contextmenu", () => useStore.getState().drawing && useStore.getState().finishDrawing());
      })
      .catch((e) => setError(errorText(e)));
    return () => {
      gone = true;
      m?.remove();
      setMap(null);
    };
  }, []);

  // --- Dataset layers ----------------------------------------------------------------------------
  const spec = JSON.stringify([
    ...(basemap?.kind === "raster"
      ? [{ id: "basemap", tiles: [maplibreTemplate(basemap)], alpha: basemapOpacity, kind: "raster", b: basemap.bounds ? [basemap.bounds[0], basemap.bounds[1], 0, basemap.bounds[2], basemap.bounds[3], 0] : null, credit: basemap.attribution, max: basemap.max_zoom, size: basemap.tile_size, tms: basemap.tms }]
      : []),
    ...shown.flatMap(({ dataset: d, layer: l }) =>
      d.kind === "raster"
        ? [{ id: `ds-${d.id}`, kind: "raster", b: d.render.bounds, alpha: l.opacity, credit: d.attribution, max: d.render.max_zoom ?? 22, tiles: [`${api}/datasets/${d.id}/v${d.version}/tiles/{z}/{x}/{y}.png${l.style.hillshade && !sun ? "?style=hillshade" : ""}`] }]
        : d.kind === "vector" || d.kind === "imagery"
          ? [{ id: `ds-${d.id}`, kind: "vector", b: d.render.bounds, alpha: l.opacity, credit: d.attribution, max: 20, tiles: [`${api}/datasets/${d.id}/v${d.version}/mvt/{z}/{x}/{y}.pbf?r=${encodeURIComponent(JSON.stringify(d.render.bounds))}`] }]
          : [],
    ),
    ...(result?.artifacts.raster ? [{ id: "res", kind: "raster", b: [...result.artifacts.raster.bounds.slice(0, 2), 0, ...result.artifacts.raster.bounds.slice(2), 0], alpha: 0.9, credit: "", max: 22, tiles: [`${api}/results/${result.id}/tiles/{z}/{x}/{y}.png`] }] : []),
  ]);
  useEffect(() => {
    if (!map) return;
    const list = JSON.parse(spec) as { id: string; kind: "raster" | "vector"; b: Bounds | null; alpha: number; credit: string; max: number; tiles: string[]; size?: number; tms?: boolean }[];
    const added: string[] = [];
    for (const s of list) {
      const tiles = s.tiles.map((t) => (t.startsWith("/") ? location.origin + t : t));
      const common = { tiles, maxzoom: s.max, attribution: s.credit, ...(s.b ? { bounds: [s.b[0], s.b[1], s.b[3], s.b[4]] as [number, number, number, number] } : {}) };
      const before = "outlines-fill";
      if (s.kind === "raster") {
        map.addSource(s.id, { type: "raster", tileSize: s.size ?? 256, ...(s.tms ? { scheme: "tms" as const } : {}), ...common });
        map.addLayer({ id: s.id, type: "raster", source: s.id, paint: { "raster-opacity": s.alpha, "raster-fade-duration": 0 } }, before);
        added.push(s.id);
      } else {
        map.addSource(s.id, { type: "vector", ...common });
        const src = { source: s.id, "source-layer": "features" } as const;
        map.addLayer({ id: `${s.id}-f`, type: "fill", ...src, filter: ["==", ["geometry-type"], "Polygon"], paint: { "fill-color": "#3c7fd0", "fill-opacity": 0.25 * s.alpha } }, before);
        map.addLayer({ id: `${s.id}-l`, type: "line", ...src, filter: ["!=", ["geometry-type"], "Point"], paint: { "line-color": "#2b64ab", "line-width": 1.5, "line-opacity": s.alpha } }, before);
        map.addLayer({ id: `${s.id}-p`, type: "circle", ...src, filter: ["==", ["geometry-type"], "Point"], paint: { "circle-color": "#3c7fd0", "circle-radius": 4, "circle-opacity": s.alpha, "circle-stroke-width": 1, "circle-stroke-color": "#ffffff" } }, before);
        added.push(`${s.id}-f`, `${s.id}-l`, `${s.id}-p`);
      }
    }
    for (const id of ["land", "borders"]) map.setLayoutProperty(id, "visibility", world ? "visible" : "none");
    return () => {
      if ((map as unknown as { _removed?: boolean })._removed) return;
      for (const l of added) if (map.getLayer(l)) map.removeLayer(l);
      for (const s of list) if (map.getSource(s.id)) map.removeSource(s.id);
    };
  }, [map, spec, world]);

  // --- Offline street map ------------------------------------------------------------------------
  const streets = basemap?.kind === "pmtiles" ? basemap : null;
  useEffect(() => {
    if (!map || !streets) return;
    let gone = false;
    const added: string[] = [];
    void (async () => {
      const [ml, { Protocol }, { layers, namedFlavor }, { archive }] = await Promise.all([import("maplibre-gl"), import("pmtiles"), import("@protomaps/basemaps"), import("./streets")]);
      if (gone) return;
      if (!protocol) {
        protocol = new Protocol();
        ml.addProtocol("pmtiles", protocol.tile);
      }
      const file = archive(streets.url);
      protocol.add(file);
      map.addSource("streets", { type: "vector", url: `pmtiles://${file.source.getKey()}`, attribution: streets.attribution });
      // Below everything else. Icons are left out: they would need an online sprite.
      const first = map.getStyle().layers.find((l) => !["water", "land", "borders"].includes(l.id))?.id;
      for (const l of layers("streets", namedFlavor(streets.theme ?? "light"), { lang: "en" })) {
        if (l.type === "background") continue;
        if (l.type === "symbol" && l.layout) for (const k of Object.keys(l.layout)) if (k.startsWith("icon-")) delete (l.layout as Record<string, unknown>)[k];
        const id = `streets-${l.id}`;
        map.addLayer({ ...l, id } as Parameters<MapLibre["addLayer"]>[0], first);
        added.push(id);
      }
    })().catch((e) => !gone && useStore.getState().notify(`Street map: ${errorText(e)}`, "error"));
    return () => {
      gone = true;
      if ((map as unknown as { _removed?: boolean })._removed) return;
      for (const l of added) if (map.getLayer(l)) map.removeLayer(l);
      if (map.getSource("streets")) map.removeSource("streets");
    };
  }, [map, streets]);

  // A service that answers nothing must not leave an unexplained blank map.
  useEffect(() => {
    if (!map || basemap?.kind !== "raster") return;
    let failed = 0;
    const on = (e: unknown) => {
      if ((e as { sourceId?: string }).sourceId === "basemap" && ++failed === 8) useStore.getState().notify(`${basemap.name} does not answer. The bundled world map is shown instead.`, "error");
    };
    map.on("error", on);
    return () => void map.off("error", on);
  }, [map, basemap]);

  // --- GeoJSON overlays --------------------------------------------------------------------------
  useEffect(() => {
    if (!map) return;
    const put = (id: string, features: FeatureCollection["features"]) => map.getSource<GeoJSONSource>(id)?.setData({ type: "FeatureCollection", features });
    put("outlines", shown.flatMap(({ dataset: d }) => {
      const b = d.render.bounds;
      if (!b || d.kind === "vector" || d.kind === "imagery") return [];
      return [{ type: "Feature" as const, properties: { id: d.id }, geometry: { type: "Polygon" as const, coordinates: [[[b[0], b[1]], [b[3], b[1]], [b[3], b[4]], [b[0], b[4]], [b[0], b[1]]]] } }];
    }));
    put("assets", (assets?.features ?? []).map((f) => ({ ...f, properties: { ...f.properties, stroke: CONDITION_COLOR[f.properties?.condition as string] ?? "#fff", selected: selection?.type === "asset" && selection.id === f.properties?.id } })));
    put("defects", (defects ?? []).flatMap((d) => (d.geometry && !["verified", "rejected"].includes(d.status) ? [{ type: "Feature" as const, properties: { id: d.id }, geometry: d.geometry }] : [])));
  }, [map, shown, assets, defects, selection]);

  useEffect(() => {
    map?.getSource<GeoJSONSource>("result")?.setData(result?.overlay ?? EMPTY);
  }, [map, result]);

  useEffect(() => {
    if (!map) return;
    const c = drawing?.points ?? [];
    const closed = drawing?.kind === "area" || drawing?.kind === "polygon";
    const features: FeatureCollection["features"] = c.map((p) => ({ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: p } }));
    if (closed && c.length > 2) features.push({ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [[...c, c[0]!]] } });
    else if (c.length > 1) features.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: c } });
    map.getSource<GeoJSONSource>("drawing")?.setData({ type: "FeatureCollection", features });
    map.getCanvas().style.cursor = drawing ? "crosshair" : "";
  }, [map, drawing]);

  // --- Camera ------------------------------------------------------------------------------------
  useEffect(() => {
    if (!map || !target) return;
    const b = target.bounds;
    // In split view the 3D camera moves and this map follows it.
    if (useStore.getState().mode === "2d") map.fitBounds([b[0], b[1], b[3], b[4]], { padding: 60, duration: 600, maxZoom: 21 });
  }, [map, target]);

  useEffect(() => {
    if (!map || !view || view.source === "2d" || !synced) return;
    map.jumpTo({ center: [view.lon, view.lat], zoom: rangeToZoom(view.range, view.lat, map.getCanvas().clientHeight, FOVY), bearing: view.heading }, { sync: true });
  }, [map, view, synced]);

  return (
    <div className="absolute inset-0">
      {/* Sized by width and height: MapLibre sets position: relative on its container. */}
      <div ref={host} className="h-full w-full" data-testid="view-2d" role="application" aria-label="2D map" />
      {error && <p role="alert" className="absolute inset-0 grid place-items-center bg-[#cfdadd] p-8 text-sm">{error}</p>}
    </div>
  );
}
