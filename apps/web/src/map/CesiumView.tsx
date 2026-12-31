"use client";

import type * as CesiumModule from "cesium";
import { useEffect, useRef, useState } from "react";
import { errorText } from "@/lib/api";
import { differs, type View } from "@/lib/camera";
import { CONDITION_COLOR, merge } from "@/lib/geo";
import { budgetError, cesiumTemplate, presetOf, REDUCED, roleOf } from "@/lib/render";
import { type Selection, useStore } from "@/lib/store";
import type { Bounds, Position3 } from "@/lib/types";
import { addGeometry, type Cesium, cloudStyle, deviationStyle, loadCesium, modelStyle, sphereOf } from "./cesium";
import { streetImagery } from "./streets";
import { decode, encode, ROLE_LOOK, useFeatureCollections, useMapData } from "./shared";

export interface Scene {
  C: Cesium;
  widget: CesiumModule.CesiumWidget;
  tilesets: Map<string, CesiumModule.Cesium3DTileset>;
  things: Record<string, { points: CesiumModule.PointPrimitiveCollection; source: CesiumModule.CustomDataSource }>;
}

/** The running 3D view, for commands that act on it from outside. */
export const live: { scene: Scene | null } = { scene: null };

/** The zoom level at which a raster covers about one tile. Starting there skips a slow descent from the whole world. */
const firstLevel = (b: Bounds) => Math.max(0, Math.min(20, Math.floor(Math.log2(360 / Math.max(b[3] - b[0], b[4] - b[1], 1e-6)))));

/** Satellite imagery of Cesium ion. It comes from Bing, which Cesium would load over plain http on an http page. */
async function ionImagery(C: Cesium, token: string) {
  const r = await fetch("https://api.cesium.com/v1/assets/2/endpoint", { headers: { Authorization: `Bearer ${token}` } });
  if (!r.ok) throw new Error(r.status === 401 ? "Cesium ion does not accept the token" : `Cesium ion answered with error ${r.status}`);
  const e = (await r.json()) as { externalType?: string; options?: { url: string; key: string; mapStyle: string }; attributions?: { html: string; collapsible: boolean }[] };
  if (e.externalType !== "BING" || !e.options) return { provider: await C.createWorldImageryAsync(), credits: [] };
  const { url, key, mapStyle } = e.options;
  const provider = await C.BingMapsImageryProvider.fromUrl(url, { key, mapStyle: mapStyle as InstanceType<Cesium["BingMapsImageryProvider"]>["mapStyle"], tileProtocol: "https" });
  return { provider, credits: (e.attributions ?? []).map((a) => new C.Credit(a.html, !a.collapsible)) };
}

export default function CesiumView() {
  const host = useRef<HTMLDivElement>(null);
  const [scene, setScene] = useState<Scene | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(0);
  const { base, shown, on, assets: allAssets, defects: allDefects, basemap, config, extent } = useMapData();
  const { selection, drawing, result, terrain, clip, target, view, synced, viz, quality, sun, sunFrom, exaggeration, presenting, orbit, google, googleDrop, basemapOpacity } = useStore();
  const chosen = useStore((s) => s.basemap);
  const [slowAt, setSlowAt] = useState<string | null>(null);
  const slow = slowAt === quality;
  const preset = presetOf(quality, slow);
  // Markers belong to the engineering view. Other modes show the place itself.
  const marks = viz === "engineering" && !presenting;
  const assets = marks ? allAssets : undefined;
  const defects = marks ? allDefects : undefined;
  const compare = useStore((s) => s.compare);
  const vectors = shown.filter((s) => s.dataset.kind === "vector" || s.dataset.kind === "imagery");
  const features = useFeatureCollections(vectors.map((v) => v.dataset.id));
  const selectedAsset = selection?.type === "asset" ? assets?.features.find((f) => f.properties?.id === selection.id) : undefined;
  const level = merge(on.flatMap((s) => (s.dataset.render.bounds && !["vector", "photo"].includes(roleOf(s.dataset)) ? [s.dataset.render.bounds] : [])))?.[2] ?? 0;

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
        // Undo the stretching of heights, which is only for display.
        const h = s.verticalExaggerationRelativeHeight + (c.height - s.verticalExaggerationRelativeHeight) / s.verticalExaggeration;
        return [C.Math.toDegrees(c.longitude), C.Math.toDegrees(c.latitude), h];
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
      live.scene = created;
      setScene(created);
    };
    start().catch((e) => !gone && setError(errorText(e)));
    return () => {
      gone = true;
      live.scene = null;
      handler?.destroy();
      widget?.destroy();
      setScene(null);
    };
  }, []);

  // --- Rendering quality -------------------------------------------------------------------------
  useEffect(() => {
    if (!scene) return;
    const { C, widget, tilesets } = scene;
    const s = widget.scene;
    widget.useBrowserRecommendedResolution = !preset.native;
    widget.resolutionScale = preset.scale;
    s.msaaSamples = preset.msaa;
    s.postProcessStages.fxaa.enabled = preset.msaa === 1;
    s.globe.maximumScreenSpaceError = preset.groundError;
    for (const t of tilesets.values()) {
      t.maximumScreenSpaceError = preset.tileError;
      t.cacheBytes = preset.cacheMb * 1024 ** 2;
      t.maximumCacheOverflowBytes = preset.cacheMb * 512 * 1024;
    }
    const occlusion = s.postProcessStages.ambientOcclusion;
    // It works on depth, which splats and points do not write in a useful way.
    occlusion.enabled = preset.occlusion && C.PostProcessStageLibrary.isAmbientOcclusionSupported(s) && !shown.some((x) => ["splats", "points"].includes(roleOf(x.dataset)));
    if (occlusion.enabled) Object.assign(occlusion.uniforms, { intensity: 2.5, lengthCap: 0.4 });
    s.requestRender();
  }, [scene, preset, shown, loaded]);

  // "Automatic" and "Ultra" step down once if this computer cannot keep up while the camera moves.
  useEffect(() => {
    if (!scene || !REDUCED[quality] || slow) return;
    const enough = quality === "ultra" ? 30 : 90;
    const s = scene.widget.scene;
    let last = 0;
    let frames: number[] = [];
    return s.postRender.addEventListener(() => {
      const now = performance.now();
      const gap = now - last;
      last = now;
      if (gap > 400 || document.hidden) return; // a pause, not a slow frame
      frames.push(gap);
      if (frames.length < enough) return;
      const median = frames.sort((x, y) => x - y)[enough >> 1]!;
      frames = [];
      if (median > 60) {
        setSlowAt(quality);
        useStore.getState().notify(quality === "ultra" ? "This computer is too slow for all Ultra effects. Contact shading and edge smoothing were switched off." : "Graphics were reduced to keep the view responsive. Change this under View.");
      }
    });
  }, [scene, quality, slow]);

  // Limits points in view, whatever the size of the clouds.
  useEffect(() => {
    if (!scene) return;
    const { widget, tilesets } = scene;
    let last = 0;
    return widget.scene.postRender.addEventListener(() => {
      if (performance.now() - last < 300) return;
      last = performance.now();
      const clouds = [...tilesets.values()].filter((t) => "geotwinCloud" in t && t.show);
      const points = clouds.reduce((n, t) => n + ((t as unknown as { statistics?: { numberOfPointsSelected?: number } }).statistics?.numberOfPointsSelected ?? 0), 0);
      for (const t of clouds) {
        const next = budgetError(t.maximumScreenSpaceError, preset.tileError, points, preset.points);
        if (next !== t.maximumScreenSpaceError) {
          t.maximumScreenSpaceError = next;
          widget.scene.requestRender();
        }
      }
    });
  }, [scene, preset]);

  // --- Light, air and relief ---------------------------------------------------------------------
  const centre = extent && `${(extent[0] + extent[3]) / 2},${(extent[1] + extent[4]) / 2}`;
  useEffect(() => {
    if (!scene) return;
    const { C, widget } = scene;
    const s = widget.scene;
    // The light is fixed to the place. Cesium's default is the real sun, which left models dark at night.
    s.globe.enableLighting = sun;
    s.shadowMap.enabled = sun && preset.shadows;
    s.shadowMap.size = 2048;
    s.shadowMap.softShadows = true;
    s.shadowMap.maximumDistance = 3000;
    s.globe.shadows = C.ShadowMode.RECEIVE_ONLY;
    {
      const [lon, lat] = (centre ?? "0,0").split(",").map(Number) as [number, number];
      const frame = C.Transforms.eastNorthUpToFixedFrame(C.Cartesian3.fromDegrees(lon, lat));
      const a = C.Math.toRadians(sunFrom);
      const down = sun ? new C.Cartesian3(-Math.sin(a), -Math.cos(a), -0.9) : new C.Cartesian3(0.35, 0.5, -1);
      s.light = new C.DirectionalLight({ direction: C.Cartesian3.normalize(C.Matrix4.multiplyByPointAsVector(frame, down, new C.Cartesian3()), new C.Cartesian3()), intensity: 2.4 });
    }
    if (!s.skyAtmosphere) s.skyAtmosphere = new C.SkyAtmosphere();
    s.skyAtmosphere.show = presenting;
    s.globe.showGroundAtmosphere = presenting;
    s.fog.enabled = presenting;
    s.globe.depthTestAgainstTerrain = presenting;
    s.requestRender();
  }, [scene, sun, sunFrom, preset, presenting, centre]);

  useEffect(() => {
    if (!scene) return;
    scene.widget.scene.verticalExaggerationRelativeHeight = level;
    scene.widget.scene.verticalExaggeration = exaggeration;
    scene.widget.scene.requestRender();
  }, [scene, exaggeration, level]);

  // --- Base map and ground -----------------------------------------------------------------------
  const ionToken = config?.ion_token;
  useEffect(() => {
    if (!scene) return;
    const { C, widget } = scene;
    const added: CesiumModule.ImageryLayer[] = [];
    const stop: (() => void)[] = [];
    let gone = false;
    const add = (provider: CesiumModule.ImageryProvider, alpha = 1) => {
      const l = widget.imageryLayers.addImageryProvider(provider, added.length);
      l.alpha = alpha;
      added.push(l);
      return l;
    };
    void (async () => {
      if (chosen === "none") return;
      // The bundled world map lies below every other map: it fills gaps and works offline.
      const world = await C.TileMapServiceImageryProvider.fromUrl("/cesium/Assets/Textures/NaturalEarthII");
      if (gone) return;
      // It is only context. Muted, it does not compete with the data.
      Object.assign(add(world), { saturation: 0.25, brightness: 0.8 });
      if (chosen === "ion" && ionToken) {
        C.Ion.defaultAccessToken = ionToken;
        const { provider, credits } = await ionImagery(C, ionToken);
        if (gone) return;
        add(provider, basemapOpacity);
        credits.forEach((c) => widget.creditDisplay.addStaticCredit(c));
        stop.push(() => !widget.isDestroyed() && credits.forEach((c) => widget.creditDisplay.removeStaticCredit(c)));
      } else if (basemap) {
        const provider =
          basemap.kind === "pmtiles"
            ? streetImagery(C, basemap)
            : new C.UrlTemplateImageryProvider({
                url: cesiumTemplate(basemap),
                maximumLevel: basemap.max_zoom,
                tileWidth: basemap.tile_size ?? 256,
                tileHeight: basemap.tile_size ?? 256,
                credit: new C.Credit(basemap.attribution.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`), true),
                ...(basemap.bounds ? { rectangle: C.Rectangle.fromDegrees(...basemap.bounds), minimumLevel: firstLevel([basemap.bounds[0], basemap.bounds[1], 0, basemap.bounds[2], basemap.bounds[3], 0]) } : {}),
              });
        let failed = 0;
        stop.push(
          provider.errorEvent.addEventListener(() => {
            // Single missing tiles are normal. A service that answers nothing is not.
            if (++failed === 8) useStore.getState().notify(`${basemap.name} does not answer. The bundled world map is shown instead.`, "error");
          }),
        );
        // Some services accept a request and never answer. That raises no error, so watch the clock.
        const waiting = new Set<ReturnType<typeof setTimeout>>();
        let told = false;
        const ask = provider.requestImage.bind(provider);
        provider.requestImage = (x, y, level, request) => {
          const image = ask(x, y, level, request);
          if (!image || told) return image;
          const timer = setTimeout(() => {
            if (!told) useStore.getState().notify(`${basemap.name} answers slowly. Parts of the background may stay coarse.`);
            told = true;
          }, 15_000);
          waiting.add(timer);
          const done = () => {
            clearTimeout(timer);
            waiting.delete(timer);
          };
          image.then(done, done);
          return image;
        };
        stop.push(() => {
          told = true;
          waiting.forEach(clearTimeout);
        });
        add(provider, basemapOpacity);
      }
      widget.scene.requestRender();
    })().catch((e) => !gone && useStore.getState().notify(`Base map: ${errorText(e)}`, "error"));
    return () => {
      gone = true;
      stop.forEach((f) => f());
      if (!widget.isDestroyed()) added.forEach((l) => widget.imageryLayers.remove(l));
    };
  }, [scene, basemap, chosen, basemapOpacity, ionToken]);

  const ground = google
    ? undefined
    : (terrain === "auto" ? on.find((s) => s.dataset.meta.role === "dem" && !s.layer.style.surface_model) : on.find((s) => s.dataset.id === terrain))?.dataset;
  const groundUrl = ground ? `${base}/datasets/${ground.id}/v${ground.version}/terrain` : null;
  const groundKey = ground?.vertical_offset_m;
  useEffect(() => {
    if (!scene) return;
    const { C, widget } = scene;
    let gone = false;
    const flat = () => {
      const h = terrain === "ellipsoid" ? 0 : level;
      widget.terrainProvider = h === 0 ? new C.EllipsoidTerrainProvider() : new C.CustomHeightmapTerrainProvider({ width: 8, height: 8, callback: () => new Float32Array(64).fill(h) });
      widget.scene.requestRender();
    };
    if (!groundUrl) flat();
    else
      C.CesiumTerrainProvider.fromUrl(groundUrl, { requestVertexNormals: true })
        .then((t) => {
          if (gone || widget.isDestroyed()) return;
          widget.terrainProvider = t;
          widget.scene.requestRender();
        })
        .catch((e) => {
          if (gone || widget.isDestroyed()) return;
          flat();
          useStore.getState().notify(`The terrain could not be loaded: ${errorText(e)}`, "error");
        });
    return () => {
      gone = true;
    };
  }, [scene, terrain, level, groundUrl, groundKey]);

  // --- Google, only as a picture -----------------------------------------------------------------
  const googleKey = config?.google_key;
  useEffect(() => {
    if (!scene || !google || !googleKey) return;
    const { C, widget } = scene;
    let gone = false;
    let tiles: CesiumModule.Cesium3DTileset | null = null;
    widget.scene.globe.show = false;
    C.createGooglePhotorealistic3DTileset({ key: googleKey, onlyUsingWithGoogleGeocoder: true }, { showCreditsOnScreen: true })
      .then((t) => {
        if (gone || widget.isDestroyed()) return t.destroy();
        tiles = widget.scene.primitives.add(t) as CesiumModule.Cesium3DTileset;
        const [lon, lat] = (centre ?? "0,0").split(",").map(Number) as [number, number];
        const at = C.Cartesian3.fromDegrees(lon, lat);
        const shift = C.Cartesian3.multiplyByScalar(C.Ellipsoid.WGS84.geodeticSurfaceNormal(at), -googleDrop, new C.Cartesian3());
        t.modelMatrix = C.Matrix4.fromTranslation(shift);
        widget.scene.requestRender();
      })
      .catch((e) => {
        if (gone) return;
        useStore.setState({ google: false });
        useStore.getState().notify(`Google 3D is not available: ${errorText(e)}`, "error");
      });
    return () => {
      gone = true;
      if (widget.isDestroyed()) return;
      widget.scene.globe.show = true;
      if (tiles) widget.scene.primitives.remove(tiles);
      widget.scene.requestRender();
    };
  }, [scene, google, googleKey, googleDrop, centre]);

  // --- Tilesets ----------------------------------------------------------------------------------
  const wanted = JSON.stringify([
    ...shown.flatMap((s) =>
      s.dataset.render.tileset ? [[s.dataset.id, `${base}/datasets/${s.dataset.id}/v${s.dataset.version}/files/${s.dataset.render.tileset}?r=${s.dataset.provenance?.length ?? JSON.stringify(s.dataset.render.bounds)}`]] : [],
    ),
    ...(result?.artifacts.tileset ? [["result", `${base}/results/${result.id}/files/${result.artifacts.tileset.path}`]] : []),
  ]);
  const clouds = useRef(new Set<string>());
  useEffect(() => {
    clouds.current = new Set(["result", ...shown.filter((x) => roleOf(x.dataset) === "points").map((x) => x.dataset.id)]);
  }, [shown]);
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
      C.Cesium3DTileset.fromUrl(url, { maximumScreenSpaceError: 8 })
        .then((t) => {
          if (gone || widget.isDestroyed() || tilesets.has(key)) return t.destroy();
          Object.assign(t, { geotwin: id }, clouds.current.has(id) ? { geotwinCloud: true } : {});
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
      if (!s || s.dataset.kind === "splat") continue;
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
        const colors = s.layer.style.by_condition
          ? (allAssets?.features ?? []).flatMap((f): [string, string][] => {
              const p = f.properties!;
              const c = CONDITION_COLOR[p.condition as string];
              return p.dataset_id === id && p.component_id && p.condition !== "unknown" && c ? [[p.component_id as string, c]] : [];
            })
          : [];
        t.style = new C.Cesium3DTileStyle(s.dataset.meta.pickable_components === false ? modelStyle({ ...s.layer, style: {} }, null) : modelStyle(s.layer, marks ? part : null, colors));
      }
      // Buildings shade the ground but not themselves: at city scale that only draws stripes.
      t.shadows = roleOf(s.dataset) === "model" ? C.ShadowMode.CAST_ONLY : C.ShadowMode.DISABLED;
      t.splitDirection = s.side === "before" ? C.SplitDirection.LEFT : s.side === "after" ? C.SplitDirection.RIGHT : C.SplitDirection.NONE;
    }
    widget.scene.splitPosition = compare?.position ?? 0.5;
    widget.scene.requestRender();
  }, [scene, shown, selection, selectedAsset, result, compare?.position, loaded, allAssets, marks]);

  // --- Aerial photo on models --------------------------------------------------------------------
  const photo = on.find((s) => roleOf(s.dataset) === "photo" && s.dataset.render.bounds)?.dataset;
  const draped = JSON.stringify(
    photo ? [`${base}/datasets/${photo.id}/v${photo.version}/tiles/{z}/{x}/{y}.png?large=1`, (photo.render.max_zoom ?? 22) - 1, photo.render.bounds, shown.filter((s) => roleOf(s.dataset) === "model" && s.layer.style.drape).map((s) => s.dataset.id)] : null,
  );
  useEffect(() => {
    const spec = JSON.parse(draped) as [string, number, Bounds, string[]] | null;
    if (!scene || !spec) return;
    const { C, widget, tilesets } = scene;
    const [url, max, b, ids] = spec;
    const added = [...tilesets].flatMap(([key, t]) => {
      if (!ids.includes(key.split(" ")[0]!)) return [];
      const provider = new C.UrlTemplateImageryProvider({ url, tileWidth: 512, tileHeight: 512, maximumLevel: max, rectangle: C.Rectangle.fromDegrees(b[0], b[1], b[3], b[4]) });
      // Cesium multiplies the photo by the colours of the model, which turned grey roofs red. Take them out again.
      t.customShader = new C.CustomShader({
        fragmentShaderText: "void fragmentMain(FragmentInput fsInput, inout czm_modelMaterial material) { material.diffuse /= max(fsInput.attributes.color_0.rgb, vec3(0.02)); }",
      });
      return [[t, t.imageryLayers.addImageryProvider(provider)] as const];
    });
    widget.scene.requestRender();
    return () => {
      for (const [t, l] of added)
        if (!t.isDestroyed()) {
          t.imageryLayers.remove(l);
          t.customShader = undefined;
        }
    };
  }, [scene, draped, loaded]);

  // --- Credits -----------------------------------------------------------------------------------
  const credits = JSON.stringify([...new Set(shown.map((s) => s.dataset.attribution).filter(Boolean))]);
  useEffect(() => {
    if (!scene) return;
    const { C, widget } = scene;
    // Entity encoding: attributions are text from users, and Cesium reads credits as HTML.
    const safe = (t: string) => t.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
    const added = (JSON.parse(credits) as string[]).map((t) => new C.Credit(safe(t), true));
    added.forEach((c) => widget.creditDisplay.addStaticCredit(c));
    widget.scene.requestRender();
    return () => {
      if (!widget.isDestroyed()) added.forEach((c) => widget.creditDisplay.removeStaticCredit(c));
    };
  }, [scene, credits]);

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
        ? [{ url: `${base}/datasets/${s.dataset.id}/v${s.dataset.version}/tiles/{z}/{x}/{y}.png?large=1${s.layer.style.hillshade && !sun ? "&style=hillshade" : ""}`, b: s.dataset.render.bounds, alpha: s.layer.opacity, size: 512, max: (s.dataset.render.max_zoom ?? 22) - 1 }]
        : [],
    ),
    ...(result?.artifacts.raster ? [{ url: `${base}/results/${result.id}/tiles/{z}/{x}/{y}.png`, b: [...result.artifacts.raster.bounds.slice(0, 2), 0, ...result.artifacts.raster.bounds.slice(2), 0], alpha: 0.9, size: 256, max: 22 }] : []),
  ]);
  useEffect(() => {
    if (!scene) return;
    const { C, widget } = scene;
    const added = (JSON.parse(rasters) as { url: string; b: Bounds; alpha: number; size: number; max: number }[]).map(({ url, b, alpha, size, max }) => {
      const l = widget.imageryLayers.addImageryProvider(
        new C.UrlTemplateImageryProvider({ url, tileWidth: size, tileHeight: size, maximumLevel: max, minimumLevel: Math.min(firstLevel(b), max), rectangle: C.Rectangle.fromDegrees(b[0], b[1], b[3], b[4]) }),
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
    widget.camera.flyToBoundingSphere(s, { duration: 0.8, offset: new C.HeadingPitchRange(widget.camera.heading, C.Math.toRadians(-40), s.radius * 1.8) });
  }, [scene, target]);

  useEffect(() => {
    if (!scene || !orbit) return;
    const { C, widget } = scene;
    const camera = widget.camera;
    const v = readView(C, widget, height.current);
    if (!v) return;
    const at = C.Cartesian3.fromDegrees(v.lon, v.lat, height.current);
    let last = performance.now();
    let frame = 0;
    const turn = () => {
      const now = performance.now();
      camera.lookAtTransform(C.Transforms.eastNorthUpToFixedFrame(at));
      camera.rotateRight(((now - last) / 1000) * C.Math.toRadians(6));
      camera.lookAtTransform(C.Matrix4.IDENTITY);
      last = now;
      widget.scene.requestRender();
      frame = requestAnimationFrame(turn);
    };
    frame = requestAnimationFrame(turn);
    return () => cancelAnimationFrame(frame);
  }, [scene, orbit]);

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

/** Records the 3D view until `stop` is called. */
export async function startVideo(credits: string[]): Promise<() => Promise<Blob>> {
  const now = live.scene;
  if (!now) throw new Error("The 3D view is not open");
  const { record, videoType } = await import("./record");
  const type = videoType();
  if (!type) throw new Error("this browser cannot record video");
  const { scene } = now.widget;
  let r: ReturnType<typeof record> | null = null;
  // The browser empties the canvas after each frame, so it is copied while it is still full.
  const off = scene.postRender.addEventListener(() => {
    r ??= record(scene.canvas, credits, type);
    r.frame();
  });
  // A still view is drawn too. Otherwise the video would skip the time in which nothing moves.
  let next = 0;
  const draw = () => {
    if (now.widget.isDestroyed()) return;
    scene.requestRender();
    next = requestAnimationFrame(draw);
  };
  draw();
  return async () => {
    try {
      if (!r) throw new Error("nothing was drawn");
      return await r.stop();
    } finally {
      cancelAnimationFrame(next);
      off();
    }
  };
}

/** A picture with `scale` times the pixels of the view, including the credits its data require. */
export async function takePicture(scale: number, credits: string[]): Promise<Blob> {
  const now = live.scene;
  if (!now) throw new Error("The 3D view is not open");
  const { widget: w } = now;
  const s = w.scene;
  const old = w.resolutionScale;
  // Beyond 4K, integrated graphics ran out of memory and lost the whole view.
  const limit = 3840 / Math.max(w.canvas.width, w.canvas.height);
  const samples = s.msaaSamples;
  const occlusion = s.postProcessStages.ambientOcclusion;
  const shaded = occlusion.enabled;
  try {
    // The many extra pixels already smooth the edges.
    s.msaaSamples = 1;
    occlusion.enabled = false;
    w.resolutionScale = old * Math.max(1, Math.min(scale, limit));
    w.resize();
    // Larger pictures need finer tiles. Wait for them, but not forever.
    const end = performance.now() + 15_000;
    let calm = 0;
    while (performance.now() < end && calm < 5) {
      s.requestRender();
      s.render();
      const ready = s.globe.tilesLoaded && [...now.tilesets.values()].every((t) => !t.show || t.tilesLoaded);
      calm = ready ? calm + 1 : 0;
      await new Promise((r) => setTimeout(r, 60));
    }
    // Without a request this draws nothing, and the browser has already emptied the last frame.
    s.requestRender();
    s.render();
    if (s.canvas.getContext("webgl2")?.isContextLost()) throw new Error("the graphics card ran out of memory. Reload the page and choose a lower quality");
    const out = document.createElement("canvas");
    out.width = w.canvas.width;
    out.height = w.canvas.height;
    const g = out.getContext("2d")!;
    g.drawImage(w.canvas, 0, 0);
    const size = Math.max(12, Math.round(out.width / 130));
    g.font = `${size}px sans-serif`;
    const text = credits.join(" | ");
    const width = Math.min(g.measureText(text).width + size, out.width);
    g.fillStyle = "rgba(255,255,255,0.8)";
    g.fillRect(out.width - width, out.height - size * 1.7, width, size * 1.7);
    g.fillStyle = "#1c2628";
    g.fillText(text, out.width - width + size / 2, out.height - size * 0.55, out.width - size);
    return await new Promise((ok, no) => out.toBlob((b) => (b ? ok(b) : no(new Error("The picture is too large for this computer"))), "image/png"));
  } finally {
    w.resolutionScale = old;
    s.msaaSamples = samples;
    occlusion.enabled = shaded;
    w.resize();
    s.requestRender();
  }
}
