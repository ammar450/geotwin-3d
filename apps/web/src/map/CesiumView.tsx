"use client";

import type * as CesiumModule from "cesium";
import { useEffect, useRef, useState } from "react";
import { errorText } from "@/lib/api";
import { differs, type View } from "@/lib/camera";
import { CONDITION_COLOR, merge } from "@/lib/geo";
import { type Selection, useStore } from "@/lib/store";
import type { Bounds, Position3 } from "@/lib/types";
import { addGeometry, type Cesium, cloudStyle, deviationStyle, loadCesium, modelStyle, sphereOf } from "./cesium";
import { decode, encode, ROLE_LOOK, useFeatureCollections, useMapData } from "./shared";

interface Scene {
  C: Cesium;
  widget: CesiumModule.CesiumWidget;
  tilesets: Map<string, CesiumModule.Cesium3DTileset>;
  things: Record<string, { points: CesiumModule.PointPrimitiveCollection; source: CesiumModule.CustomDataSource }>;
}

/** The zoom level at which a raster covers about one tile. Starting there skips a slow descent from the whole world. */
const firstLevel = (b: Bounds) => Math.max(0, Math.min(20, Math.floor(Math.log2(360 / Math.max(b[3] - b[0], b[4] - b[1], 1e-6)))));

export default function CesiumView() {
  const host = useRef<HTMLDivElement>(null);
  const [scene, setScene] = useState<Scene | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(0);
  const { base, shown, assets, defects } = useMapData();
  const { selection, drawing, result, terrain, basemap, clip, target, view, synced } = useStore();
  const compare = useStore((s) => s.compare);
  const vectors = shown.filter((s) => s.dataset.kind === "vector" || s.dataset.kind === "imagery");
  const features = useFeatureCollections(vectors.map((v) => v.dataset.id));
  const selectedAsset = selection?.type === "asset" ? assets?.features.find((f) => f.properties?.id === selection.id) : undefined;
  const level = merge(shown.flatMap((s) => (s.dataset.render.bounds && s.dataset.kind !== "vector" ? [s.dataset.render.bounds] : [])))?.[2] ?? 0;

  const height = useRef(level);
  useEffect(() => {
    height.current = level;
  }, [level]);

  // --- Start and stop ----------------------------------------------------------------------------
  useEffect(() => {
    let widget: CesiumModule.CesiumWidget | null = null;
    let gone = false;
    let handler: CesiumModule.ScreenSpaceEventHandler | null = null;
    const start = async () => {
      const C = await loadCesium();
      if (gone || !host.current) return;
      widget = new C.CesiumWidget(host.current, {
        baseLayer: false,
        requestRenderMode: true,
        maximumRenderTimeChange: Infinity,
        // Multisampling more than halved the frame rate on integrated graphics; FXAA costs little.
        msaaSamples: 1,
        skyAtmosphere: false,
        skyBox: false,
      });
      const w = widget;
      const s = w.scene;
      s.postProcessStages.fxaa.enabled = true;
      s.backgroundColor = C.Color.fromCssColorString("#dfe5e6");
      s.fog.enabled = false;
      s.globe.showGroundAtmosphere = false;
      s.globe.depthTestAgainstTerrain = false;
      s.globe.baseColor = C.Color.fromCssColorString("#5b6b70");
      s.screenSpaceCameraController.enableCollisionDetection = false;
      s.camera.setView({ destination: C.Cartesian3.fromDegrees(10, 45, 9_000_000) });
      const things: Scene["things"] = {};
      for (const name of ["features", "assets", "defects", "result", "drawing"]) {
        const source = new C.CustomDataSource(name);
        void w.dataSources.add(source);
        things[name] = { points: s.primitives.add(new C.PointPrimitiveCollection()), source };
      }

      const locate = (p: CesiumModule.Cartesian2): Position3 | null => {
        let hit: CesiumModule.Cartesian3 | undefined;
        if (s.pickPositionSupported && s.pick(p)) hit = s.pickPosition(p);
        const ray = s.camera.getPickRay(p);
        if (!hit && ray) hit = s.globe.pick(ray, s);
        if (!hit) return null;
        const c = C.Cartographic.fromCartesian(hit);
        return [C.Math.toDegrees(c.longitude), C.Math.toDegrees(c.latitude), c.height];
      };
      const picked = (p: CesiumModule.Cartesian2): Selection | null => {
        for (const o of s.drillPick(p, 6)) {
          const direct = decode(o.id?.name ?? o.id);
          if (direct) return direct;
          const dataset = (o.primitive as { geotwin?: string } | undefined)?.geotwin ?? (o.tileset as { geotwin?: string } | undefined)?.geotwin;
          if (!dataset) continue;
          const id = o instanceof C.Cesium3DTileFeature ? (o.getProperty("id") as string | undefined) : undefined;
          return id ? { type: "component", dataset, id } : { type: "dataset", id: dataset };
        }
        return null;
      };
      handler = new C.ScreenSpaceEventHandler(s.canvas);
      handler.setInputAction((e: { position: CesiumModule.Cartesian2 }) => {
        const st = useStore.getState();
        if (st.drawing) {
          const at = locate(e.position);
          if (at) st.addPoint(at);
        } else st.select(picked(e.position));
      }, C.ScreenSpaceEventType.LEFT_CLICK);
      handler.setInputAction(() => useStore.getState().finishDrawing(), C.ScreenSpaceEventType.LEFT_DOUBLE_CLICK);
      handler.setInputAction(() => useStore.getState().drawing && useStore.getState().finishDrawing(), C.ScreenSpaceEventType.RIGHT_CLICK);
      let last = 0;
      handler.setInputAction((e: { endPosition: CesiumModule.Cartesian2 }) => {
        // Depth picking stalls the GPU, so the coordinate display updates ten times a second.
        if (performance.now() - last < 100) return;
        last = performance.now();
        useStore.setState({ cursor: locate(e.endPosition) });
      }, C.ScreenSpaceEventType.MOUSE_MOVE);

      s.camera.percentageChanged = 0.002;
      s.camera.changed.addEventListener(() => {
        const v = readView(C, w, height.current);
        const now = useStore.getState().view;
        if (v && differs(now, v)) useStore.setState({ view: { ...v, source: "3d" } });
      });
      s.renderError.addEventListener((_: unknown, e: unknown) => setError(`3D rendering stopped: ${errorText(e)}`));
      const created = { C, widget: w, tilesets: new Map(), things };
      // Read-only handle for end-to-end tests and benchmarks.
      (window as unknown as { __geotwin3d?: unknown }).__geotwin3d = created;
      setScene(created);
    };
    start().catch((e) => !gone && setError(errorText(e)));
    return () => {
      gone = true;
      handler?.destroy();
      widget?.destroy();
      setScene(null);
    };
  }, []);

  // --- Base map and ground -----------------------------------------------------------------------
  useEffect(() => {
    if (!scene) return;
    const { C, widget } = scene;
    let layer: CesiumModule.ImageryLayer | null = null;
    let gone = false;
    void (async () => {
      const provider =
        basemap === "natural"
          ? await C.TileMapServiceImageryProvider.fromUrl("/cesium/Assets/Textures/NaturalEarthII")
          : basemap === "osm"
            ? new C.OpenStreetMapImageryProvider({ url: "https://tile.openstreetmap.org/" })
            : null;
      if (gone || !provider) return;
      layer = widget.imageryLayers.addImageryProvider(provider, 0);
      // The bundled world image is only context. Muted, it does not compete with the data.
      if (basemap === "natural") Object.assign(layer, { saturation: 0.25, brightness: 0.8 });
      widget.scene.requestRender();
    })().catch((e) => useStore.getState().notify(`Base map: ${errorText(e)}`, "error"));
    return () => {
      gone = true;
      if (layer && !widget.isDestroyed()) widget.imageryLayers.remove(layer);
    };
  }, [scene, basemap]);

  const ground = shown.find((s) => (terrain === "auto" ? s.dataset.status === "ready" && s.dataset.meta.role === "dem" : s.dataset.id === terrain))?.dataset;
  useEffect(() => {
    if (!scene) return;
    const { C, widget } = scene;
    const flat = terrain === "ellipsoid" ? 0 : level;
    if (ground) {
      widget.terrainProvider = new C.CustomHeightmapTerrainProvider({
        width: 65,
        height: 65,
        callback: async (x, y, z) => {
          if (z < 8 || z > 22) return new Float32Array(65 * 65).fill(flat);
          const r = await fetch(`${base}/datasets/${ground.id}/v${ground.version}/terrain/${z}/${x}/${y}`);
          if (!r.ok) return new Float32Array(65 * 65).fill(flat);
          return new Float32Array(await r.arrayBuffer()).map((h) => (h === 0 ? flat : h));
        },
      });
    } else if (flat === 0) widget.terrainProvider = new C.EllipsoidTerrainProvider();
    else widget.terrainProvider = new C.CustomHeightmapTerrainProvider({ width: 8, height: 8, callback: () => new Float32Array(64).fill(flat) });
    widget.scene.requestRender();
  }, [scene, terrain, level, ground, base]);

  // --- Tilesets ----------------------------------------------------------------------------------
  const wanted = JSON.stringify([
    ...shown.flatMap((s) =>
      s.dataset.render.tileset ? [[s.dataset.id, `${base}/datasets/${s.dataset.id}/v${s.dataset.version}/files/${s.dataset.render.tileset}?r=${s.dataset.provenance?.length ?? JSON.stringify(s.dataset.render.bounds)}`]] : [],
    ),
    ...(result?.artifacts.tileset ? [["result", `${base}/results/${result.id}/files/${result.artifacts.tileset.path}`]] : []),
  ]);
  useEffect(() => {
    if (!scene) return;
    const { C, widget, tilesets } = scene;
    const list = JSON.parse(wanted) as [string, string][];
    const keep = new Set(list.map(([id, url]) => `${id} ${url}`));
    for (const [key, t] of tilesets)
      if (!keep.has(key)) {
        widget.scene.primitives.remove(t);
        tilesets.delete(key);
      }
    let gone = false;
    for (const [id, url] of list) {
      const key = `${id} ${url}`;
      if (tilesets.has(key)) continue;
      C.Cesium3DTileset.fromUrl(url, { maximumScreenSpaceError: 8, cacheBytes: 256 * 1024 ** 2, maximumCacheOverflowBytes: 128 * 1024 ** 2 })
        .then((t) => {
          if (gone || widget.isDestroyed() || tilesets.has(key)) return t.destroy();
          Object.assign(t, { geotwin: id });
          if (C.PointCloudShading.isSupported(widget.scene)) t.pointCloudShading.eyeDomeLighting = true;
          widget.scene.primitives.add(t);
          tilesets.set(key, t);
          setLoaded((n) => n + 1);
        })
        .catch((e) => useStore.getState().notify(`A 3D layer could not be loaded: ${errorText(e)}`, "error"));
    }
    widget.scene.requestRender();
    return () => {
      gone = true;
    };
  }, [scene, wanted]);

  useEffect(() => {
    if (!scene) return;
    const { C, widget, tilesets } = scene;
    for (const [key, t] of tilesets) {
      const id = key.split(" ")[0]!;
      if (id === "result") {
        const a = result?.artifacts.tileset;
        if (a) t.style = new C.Cesium3DTileStyle(deviationStyle(a.range, a.threshold));
        continue;
      }
      const s = shown.find((x) => x.dataset.id === id);
      if (!s) continue;
      if (s.dataset.kind === "pointcloud") {
        t.style = new C.Cesium3DTileStyle(cloudStyle(s.dataset, s.layer));
        // Points grow with their spacing, up to a limit, so sparse levels of detail look closed.
        t.pointCloudShading.attenuation = true;
        t.pointCloudShading.maximumAttenuation = (s.layer.style.point_size ?? 3) * 1.5;
      }
      else {
        const part =
          selection?.type === "component" && selection.dataset === id
            ? selection.id
            : selectedAsset?.properties?.dataset_id === id
              ? (selectedAsset.properties.component_id as string | null)
              : null;
        t.style = new C.Cesium3DTileStyle(modelStyle(s.layer, s.dataset.meta.pickable_components === false ? null : part));
      }
      t.splitDirection = s.side === "before" ? C.SplitDirection.LEFT : s.side === "after" ? C.SplitDirection.RIGHT : C.SplitDirection.NONE;
    }
    widget.scene.splitPosition = compare?.position ?? 0.5;
    widget.scene.requestRender();
  }, [scene, shown, selection, selectedAsset, result, compare?.position, loaded]);

  // --- Clipping ----------------------------------------------------------------------------------
  useEffect(() => {
    if (!scene) return;
    const { C, widget, tilesets } = scene;
    for (const [key, t] of tilesets) {
      const planes: CesiumModule.ClippingPlane[] = [];
      const b = shown.find((x) => x.dataset.id === key.split(" ")[0])?.dataset.render.bounds ?? (key.startsWith("result ") ? result?.artifacts.tileset?.bounds : null);
      if (clip.enabled && b) {
        // Documented in the Cesium API reference but missing from its type definitions.
        const origin = (t as unknown as { clippingPlanesOriginMatrix: CesiumModule.Matrix4 }).clippingPlanesOriginMatrix;
        const inverse = C.Matrix4.inverse(origin, new C.Matrix4());
        const add = (point: CesiumModule.Cartesian3, normal: CesiumModule.Cartesian3) => {
          const local = C.Plane.transform(C.Plane.fromPointNormal(point, normal), inverse);
          planes.push(new C.ClippingPlane(local.normal, local.distance));
        };
        const centre = C.Cartesian3.fromDegrees((b[0] + b[3]) / 2, (b[1] + b[4]) / 2, clip.top ?? b[5]);
        const frame = C.Transforms.eastNorthUpToFixedFrame(centre);
        const turn = (x: number, y: number, z: number) => C.Matrix4.multiplyByPointAsVector(frame, new C.Cartesian3(x, y, z), new C.Cartesian3());
        if (clip.top !== null) add(centre, turn(0, 0, -1));
        if (clip.azimuth !== null) {
          const a = C.Math.toRadians(clip.azimuth);
          const n = turn(-Math.sin(a), -Math.cos(a), 0);
          const at = C.Cartesian3.add(centre, C.Cartesian3.multiplyByScalar(n, -clip.offset, new C.Cartesian3()), new C.Cartesian3());
          add(at, n);
        }
      }
      t.clippingPlanes = new C.ClippingPlaneCollection({ planes, unionClippingRegions: true, edgeWidth: 1, edgeColor: C.Color.ORANGE, enabled: planes.length > 0 });
    }
    widget.scene.requestRender();
  }, [scene, clip, shown, result, loaded]);

  // --- Rasters -----------------------------------------------------------------------------------
  const rasters = JSON.stringify([
    ...shown.flatMap((s) =>
      s.dataset.kind === "raster" && s.dataset.render.bounds
        ? [{ url: `${base}/datasets/${s.dataset.id}/v${s.dataset.version}/tiles/{z}/{x}/{y}.png${s.layer.style.hillshade ? "?style=hillshade" : ""}`, b: s.dataset.render.bounds, alpha: s.layer.opacity }]
        : [],
    ),
    ...(result?.artifacts.raster ? [{ url: `${base}/results/${result.id}/tiles/{z}/{x}/{y}.png`, b: [...result.artifacts.raster.bounds.slice(0, 2), 0, ...result.artifacts.raster.bounds.slice(2), 0], alpha: 0.9 }] : []),
  ]);
  useEffect(() => {
    if (!scene) return;
    const { C, widget } = scene;
    const added = (JSON.parse(rasters) as { url: string; b: Bounds; alpha: number }[]).map(({ url, b, alpha }) => {
      const l = widget.imageryLayers.addImageryProvider(
        new C.UrlTemplateImageryProvider({ url, maximumLevel: 22, minimumLevel: firstLevel(b), rectangle: C.Rectangle.fromDegrees(b[0], b[1], b[3], b[4]) }),
      );
      l.alpha = alpha;
      return l;
    });
    widget.scene.requestRender();
    return () => {
      if (!widget.isDestroyed()) added.forEach((l) => widget.imageryLayers.remove(l));
    };
  }, [scene, rasters]);

  // --- Points, lines and areas -------------------------------------------------------------------
  useEffect(() => {
    if (!scene) return;
    const { C, widget, things } = scene;
    const { points, source } = things.features!;
    points.removeAll();
    source.entities.removeAll();
    vectors.forEach((v, i) => {
      for (const f of features[i]?.features ?? []) {
        const id = String(f.properties?.id);
        const on = selection?.type === "feature" && selection.id === id;
        if (f.geometry)
          addGeometry(C, points, source, encode({ type: "feature", dataset: v.dataset.id, id }), f.geometry, { color: on ? "#ffb020" : "#3c7fd0", size: on ? 12 : 7, width: on ? 5 : 2, fill: 0.25 * v.layer.opacity });
      }
    });
    widget.scene.requestRender();
    // `vectors` is rebuilt on every render; `shown` is its stable source.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scene, features, shown, selection]);

  useEffect(() => {
    if (!scene) return;
    const { C, widget, things } = scene;
    const { points, source } = things.assets!;
    points.removeAll();
    source.entities.removeAll();
    for (const f of assets?.features ?? []) {
      const p = f.properties!;
      const on = selection?.type === "asset" && selection.id === p.id;
      // The visible part of the model stands for its asset. Thousands of dots would hide it.
      if (!on && p.component_id && shown.some((s) => s.dataset.id === p.dataset_id)) continue;
      addGeometry(C, points, source, `asset|${p.id}`, f.geometry, { color: on ? "#ffb020" : (p.color as string), outline: CONDITION_COLOR[p.condition as string], size: on ? 15 : 10, width: on ? 6 : 4 });
    }
    widget.scene.requestRender();
  }, [scene, assets, selection, shown]);

  useEffect(() => {
    if (!scene) return;
    const { C, widget, things } = scene;
    const { points, source } = things.defects!;
    points.removeAll();
    source.entities.removeAll();
    for (const d of defects ?? [])
      if (d.geometry && !["verified", "rejected"].includes(d.status)) {
        const on = selection?.type === "defect" && selection.id === d.id;
        addGeometry(C, points, source, `defect|${d.id}`, d.geometry, { color: on ? "#ffb020" : "#c0302b", outline: "#ffffff", size: on ? 16 : 12 });
      }
    widget.scene.requestRender();
  }, [scene, defects, selection]);

  useEffect(() => {
    if (!scene) return;
    const { C, widget, things } = scene;
    const { points, source } = things.result!;
    points.removeAll();
    source.entities.removeAll();
    for (const f of result?.overlay?.features ?? []) {
      const p = f.properties ?? {};
      if (f.geometry) addGeometry(C, points, source, p.role === "hit" && !result?.params.dataset_id ? `asset|${p.id}` : "result|", f.geometry, ROLE_LOOK[p.role as string] ?? ROLE_LOOK.hit!);
    }
    widget.scene.requestRender();
  }, [scene, result]);

  useEffect(() => {
    if (!scene) return;
    const { C, widget, things } = scene;
    const { points, source } = things.drawing!;
    points.removeAll();
    source.entities.removeAll();
    if (drawing?.points.length) {
      const closed = drawing.kind === "area" || drawing.kind === "polygon";
      const c = drawing.points;
      addGeometry(C, points, source, "", { type: "MultiPoint", coordinates: c }, { color: "#ffd23f", outline: "#1c2628", size: 9 });
      if (closed && c.length > 2) addGeometry(C, points, source, "", { type: "Polygon", coordinates: [[...c, c[0]!]] }, { color: "#ffd23f" });
      else if (c.length > 1) addGeometry(C, points, source, "", { type: "LineString", coordinates: c }, { color: "#ffd23f" });
    }
    widget.canvas.style.cursor = drawing ? "crosshair" : "";
    widget.scene.requestRender();
  }, [scene, drawing]);

  // --- Camera ------------------------------------------------------------------------------------
  useEffect(() => {
    if (!scene || !target) return;
    const { C, widget } = scene;
    const s = sphereOf(C, target.bounds);
    widget.camera.flyToBoundingSphere(s, { duration: 0.8, offset: new C.HeadingPitchRange(widget.camera.heading, C.Math.toRadians(-50), s.radius * 2) });
  }, [scene, target]);

  useEffect(() => {
    if (!scene || !view || view.source === "3d" || !synced) return;
    const { C, widget } = scene;
    const now = readView(C, widget, level);
    const pitch = now && now.range < 1e6 ? now.tilt - 90 : -90;
    widget.camera.lookAt(C.Cartesian3.fromDegrees(view.lon, view.lat, level), new C.HeadingPitchRange(C.Math.toRadians(view.heading), C.Math.toRadians(pitch), view.range));
    widget.camera.lookAtTransform(C.Matrix4.IDENTITY);
    widget.scene.requestRender();
  }, [scene, view, synced, level]);

  return (
    <div className="absolute inset-0 bg-[#1c2628]">
      <div ref={host} className="cesium-host absolute inset-0" data-testid="view-3d" role="application" aria-label="3D view" />
      {!scene && !error && <p className="absolute inset-0 grid place-items-center text-sm text-white/80">Loading 3D view…</p>}
      {error && <p role="alert" className="absolute inset-0 grid place-items-center p-8 text-center text-sm text-white">{error}. The 2D map still works.</p>}
    </div>
  );
}

/**
 * What the camera looks at, on a level surface at the data's height. Picking the globe would
 * depend on which terrain tiles happen to be loaded at that moment.
 */
function readView(C: Cesium, w: CesiumModule.CesiumWidget, height: number): View | null {
  const { camera, canvas } = w.scene;
  const ray = camera.getPickRay(new C.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2));
  const r = C.Ellipsoid.WGS84.radii;
  const shell = new C.Ellipsoid(r.x + height, r.y + height, r.z + height);
  const t = ray && C.IntersectionTests.rayEllipsoid(ray, shell);
  if (!ray || !t || t.start <= 0) return null;
  const hit = C.Ray.getPoint(ray, t.start);
  const c = C.Cartographic.fromCartesian(hit);
  return {
    lon: C.Math.toDegrees(c.longitude),
    lat: C.Math.toDegrees(c.latitude),
    range: C.Cartesian3.distance(camera.positionWC, hit),
    heading: C.Math.toDegrees(camera.heading),
    tilt: 90 + C.Math.toDegrees(camera.pitch),
  };
}
