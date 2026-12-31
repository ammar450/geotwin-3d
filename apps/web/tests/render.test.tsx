import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectContext } from "@/lib/queries";
import { available, type Basemap, budgetError, cesiumTemplate, inMode, maplibreTemplate, type MapConfig, pickBasemap, PRESETS, presetOf, VIZ, vizOf } from "@/lib/render";
import { restoreDisplay, useStore } from "@/lib/store";
import type { Dataset, Project } from "@/lib/types";
import { modelStyle } from "@/map/cesium";
import { chooseViz, ViewPanel } from "@/panels/ViewPanel";

const map = (id: string, more: Partial<Basemap> = {}): Basemap => ({ id, name: id, group: "street", kind: "raster", url: "https://x.test/{z}/{x}/{y}.png", max_zoom: 19, attribution: `© ${id}`, ...more });
const local = map("local", { kind: "pmtiles", bounds: [13, 51, 14, 52] });
const config: MapConfig = { basemaps: [local, map("osm"), map("s2", { group: "satellite" }), map("air", { group: "aerial" })], hosts: ["x.test"], google_key: null, ion_token: null };
const data = (kind: string, meta: object = {}, status = "ready") => ({ id: kind, name: kind, kind, status, meta, render: {}, version: 1, attribution: "" }) as unknown as Dataset;
const all = [data("raster", { role: "dem" }), data("raster", { role: "image" }), data("mesh"), data("mesh", { textured: true }), data("pointcloud"), data("splat"), data("vector")];

const start = useStore.getState();
beforeEach(() => {
  localStorage.clear();
  useStore.setState(start, true);
});

describe("base maps", () => {
  it("uses the offline map only where it covers the data", () => {
    expect(pickBasemap("auto", config.basemaps, [13.2, 51.2, 0, 13.4, 51.4, 9])?.id).toBe("local");
    expect(pickBasemap("auto", config.basemaps, [13.2, 51.2, 0, 14.4, 51.4, 9])).toBeNull();
    expect(pickBasemap("auto", config.basemaps, null)).toBeNull();
    expect(pickBasemap("deleted", config.basemaps, null)).toBeNull();
  });

  it("writes addresses the way each map library expects them", () => {
    expect(cesiumTemplate(map("t", { tms: true }))).toContain("{reverseY}");
    const wms = map("w", { url: "https://x.test/wms?BBOX={bbox}" });
    expect(cesiumTemplate(wms)).toContain("{westProjected},{southProjected},{eastProjected},{northProjected}");
    expect(maplibreTemplate(wms)).toContain("{bbox-epsg-3857}");
  });
});

describe("visualization modes", () => {
  it.each(VIZ.filter((v) => v.show).map((v) => [v.id]))("%s never mixes two forms of the same buildings", (id) => {
    const shown = all.filter((d) => inMode(d, id)).map((d) => `${d.kind} ${JSON.stringify(d.meta)}`);
    expect(shown.filter((s) => /^(mesh|splat|pointcloud)/.test(s)).length).toBeLessThanOrEqual(1);
  });

  it("offers a mode only when finished data for it exists", () => {
    expect(available(vizOf("splats"), [data("pointcloud")])).toBe(false);
    expect(available(vizOf("mesh"), [data("mesh")])).toBe(false);
    expect(available(vizOf("mesh"), [data("mesh", { textured: true }, "processing")])).toBe(false);
    expect(available(vizOf("mesh"), [data("mesh", { textured: true })])).toBe(true);
  });

  it("chooses a fitting base map and keeps one that already fits", () => {
    chooseViz("satellite", config);
    expect(useStore.getState()).toMatchObject({ viz: "satellite", basemap: "s2", sun: false });
    chooseViz("terrain", config);
    expect(useStore.getState()).toMatchObject({ basemap: "s2", sun: true });
    chooseViz("street", config);
    expect(useStore.getState().basemap).toBe("auto");
    useStore.setState({ basemap: "osm" });
    chooseViz("street", config);
    expect(useStore.getState().basemap).toBe("osm");
  });
});

describe("quality", () => {
  it("gets finer from preset to preset", () => {
    const [p, b, u] = [PRESETS.performance, PRESETS.balanced, PRESETS.ultra];
    expect(p.tileError > b.tileError && b.tileError > u.tileError).toBe(true);
    expect(p.points < b.points && b.points < u.points).toBe(true);
  });

  it("falls back to something cheaper, but only where that is offered", () => {
    expect(presetOf("auto", false)).toBe(PRESETS.balanced);
    expect(presetOf("auto", true)).toBe(PRESETS.performance);
    expect(presetOf("ultra", true)).toMatchObject({ msaa: 1, occlusion: false, tileError: PRESETS.ultra.tileError });
    expect(presetOf("balanced", true)).toBe(PRESETS.balanced);
  });

  it("brings the number of points under the budget and then recovers", () => {
    let e = 8;
    for (let points = 9e6; points > 4e6; points *= 0.8) e = budgetError(e, 8, points, 4e6);
    expect(e).toBeGreaterThan(8);
    expect(budgetError(e, 8, 3e6, 4e6)).toBe(e);
    for (let i = 0; i < 40; i++) e = budgetError(e, 8, 1e6, 4e6);
    expect(e).toBe(8);
  });
});

describe("display settings", () => {
  it("survive a reload, and damaged ones are ignored", () => {
    const stop = restoreDisplay();
    useStore.setState({ quality: "ultra", basemap: "osm" });
    stop();
    useStore.setState(start, true);
    restoreDisplay()();
    expect(useStore.getState()).toMatchObject({ quality: "ultra", basemap: "osm" });
    localStorage.setItem("geotwin.display", "{broken");
    restoreDisplay()();
    localStorage.setItem("geotwin.display", '{"basemapOpacity":"full"}');
    useStore.setState(start, true);
    restoreDisplay()();
    expect(useStore.getState().basemapOpacity).toBe(start.basemapOpacity);
  });
});

it("hides parts and cannot be tricked by quotes in their names", () => {
  const style = modelStyle({ opacity: 1, style: { hidden_parts: ["a' || true || '"] } } as never, null);
  expect(String(style.show)).not.toContain("=== 'a' || true");
  expect(String(style.show)).toContain("!==");
});

describe("view panel", () => {
  const show = (role: string, cfg = config) => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => new Response(JSON.stringify(String(url).endsWith("/basemaps") ? cfg : String(url).endsWith("/datasets") ? [data("mesh")] : [])));
    return render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ProjectContext.Provider value={{ id: "p1", role } as Project}>
          <ViewPanel />
        </ProjectContext.Provider>
      </QueryClientProvider>,
    );
  };

  it("explains which modes lack data", async () => {
    show("viewer");
    expect(await screen.findByRole("option", { name: "Semantic 3D city" })).toBeEnabled();
    expect(screen.getByRole("option", { name: /Gaussian splats \(needs/ })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Add map service" })).toBeNull();
  });

  it("keeps Google tiles off, and offers them only with a key", async () => {
    const { unmount } = show("editor");
    expect(await screen.findByText(/needs a paid key/)).toBeVisible();
    expect(screen.queryByLabelText("Show Google 3D tiles")).toBeNull();
    unmount();
    show("editor", { ...config, google_key: "k" });
    const box = await screen.findByLabelText("Show Google 3D tiles");
    expect(box).not.toBeChecked();
    await userEvent.click(box);
    expect(useStore.getState().google).toBe(true);
  });
});
