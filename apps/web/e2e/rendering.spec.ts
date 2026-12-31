import { expect, type Page, test } from "@playwright/test";
import { lighten, slow } from "./slow";

// Uses the example project that every new organization gets. All its data is bundled.
test.describe.configure({ mode: "serial" });
let page: Page;
const outside: string[] = [];
const problems: string[] = [];

type Three = { widget: { camera: { flyTo(o: object): void }; scene: { requestRender(): void; globe: { tilesLoaded: boolean; getHeight(c: object): number | undefined } }; canvas: HTMLCanvasElement }; tilesets: Map<string, { tilesLoaded: boolean }>; C: { Cartographic: { fromDegrees(x: number, y: number): object } } };
const settled = () =>
  page.waitForFunction(() => {
    const g = (window as unknown as { __geotwin3d?: Three }).__geotwin3d;
    g?.widget.scene.requestRender();
    return !!g && g.widget.scene.globe.tilesLoaded && [...g.tilesets.values()].every((t) => t.tilesLoaded);
  }, null, { timeout: 40_000 * slow });
const mode = (name: string) => page.getByLabel("Show", { exact: true }).selectOption({ label: name });
/** Number of clearly different colours in the 3D view: a blank or failed view has only a few. */
const colours = async () => {
  const png = (await page.getByTestId("view-3d").screenshot()).toString("base64");
  return page.evaluate(async (src) => {
    const img = await createImageBitmap(await (await fetch(`data:image/png;base64,${src}`)).blob());
    const c = new OffscreenCanvas(160, 120).getContext("2d")!;
    c.drawImage(img, 0, 0, 160, 120);
    const d = c.getImageData(0, 0, 160, 120).data;
    const seen = new Set<number>();
    for (let i = 0; i < d.length; i += 4) seen.add(((d[i]! >> 4) << 8) | ((d[i + 1]! >> 4) << 4) | (d[i + 2]! >> 4));
    return seen.size;
  }, png);
};

test.beforeAll(async ({ browser, baseURL }) => {
  page = await browser.newPage();
  await lighten(page);
  page.on("pageerror", (e) => problems.push(e.message));
  // Offline: everything that is not this application is cut off and noted.
  await page.route((u) => u.origin !== new URL(baseURL!).origin && u.protocol.startsWith("http"), (r) => {
    outside.push(r.request().url());
    return r.abort();
  });
});
test.afterAll(() => page.close());

test("shows terrain, photo and buildings without internet", async () => {
  await page.goto("/login");
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Your name").fill("Test Viewer");
  await page.getByLabel("Organization").fill("Offline Works");
  await page.getByLabel("Email").fill(`e2e-r${Date.now()}@example.com`);
  await page.getByLabel("Password").fill("a long test password");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("link", { name: /Example: Dresden/ }).first()).toBeVisible();
  // Imports run in the background: wait until all three layers can be drawn.
  await expect.poll(async () => {
    const [p] = (await (await page.request.get("/api/projects")).json()) as { id: string }[];
    const d = p ? ((await (await page.request.get(`/api/projects/${p.id}/datasets`)).json()) as { status: string }[]) : [];
    return d.filter((x) => x.status === "ready").length;
  }, { timeout: 50_000 * slow }).toBe(3);
  await page.getByRole("link", { name: /Example: Dresden/ }).first().click();
  await page.getByRole("button", { name: "View", exact: true }).click();
  await settled();
  await expect.poll(colours, { timeout: 20_000 * slow }).toBeGreaterThan(60);
  expect(outside).toEqual([]);
});

test("places the ground at the height of the source data", async () => {
  // Read from GeoSN's DGM1 file at these places, in metres above sea level (DHHN2016).
  const known = [[13.7337, 51.0531, 110.624], [13.74, 51.05, 113.222]] as const;
  for (const [lon, lat, height] of known) {
    const drawn = () =>
      page.evaluate(([x, y]) => {
        const g = (window as unknown as { __geotwin3d: Three }).__geotwin3d;
        g.widget.scene.requestRender();
        return g.widget.scene.globe.getHeight(g.C.Cartographic.fromDegrees(x!, y!)) ?? NaN;
      }, [lon, lat]);
    // The ground refines step by step. In the end it has to be right.
    await expect.poll(async () => Math.abs((await drawn()) - height), { timeout: 20_000 * slow }).toBeLessThan(0.3);
  }
});

test("switches between modes", async () => {
  for (const name of ["Street map", "High-resolution aerial", "Terrain", "Semantic 3D city"]) {
    await mode(name);
    await settled();
    await expect.poll(colours, { timeout: 20_000 * slow, message: name }).toBeGreaterThan(name === "Street map" ? 8 : 25);
  }
  await expect(page.getByRole("option", { name: /Gaussian splats \(needs/ })).toBeDisabled();
});

test("reports a map service that does not answer and keeps working", async () => {
  await page.getByLabel("Base map").first().selectOption({ label: "OpenStreetMap" });
  await expect(page.getByText(/does not answer/)).toBeVisible({ timeout: 20_000 * slow });
  expect(outside.length).toBeGreaterThan(0);
  await expect.poll(colours, { timeout: 20_000 * slow }).toBeGreaterThan(25);
  await page.getByLabel("Base map").first().selectOption("auto");
});

test("reports a map service that accepts requests but never answers", async () => {
  const osm = (u: URL) => u.host === "tile.openstreetmap.org";
  await page.route(osm, () => {});
  await page.getByLabel("Base map").first().selectOption({ label: "OpenStreetMap" });
  await expect(page.getByText(/answers slowly/)).toBeVisible({ timeout: 25_000 * slow });
  await page.getByLabel("Base map").first().selectOption("auto");
  await page.unroute(osm);
});

test("survives missing and damaged tiles", async () => {
  let hit = 0;
  const broken = (u: URL) => /\/tiles\/\d+\/\d+\/\d+\.png$/.test(u.pathname) || /\.terrain$/.test(u.pathname);
  await page.route(broken, (r) => (hit++ % 2 ? r.fulfill({ status: 200, contentType: "image/png", body: "damaged" }) : r.fulfill({ status: 404 })));
  await page.reload();
  await expect(page.getByTestId("view-3d")).toBeVisible();
  await expect.poll(() => hit, { timeout: 30_000 * slow }).toBeGreaterThan(3);
  await expect(page.getByText(/2D map still works/)).toHaveCount(0);
  await page.unroute(broken);
  await page.reload();
  await page.getByRole("button", { name: "View", exact: true }).click();
  await settled();
  await expect.poll(colours, { timeout: 20_000 * slow }).toBeGreaterThan(60);
});

test("saves a sharp picture from the presentation view", async () => {
  await page.getByRole("button", { name: "Presentation view" }).click();
  await expect(page.getByRole("toolbar", { name: "Presentation" })).toBeVisible();
  const [file] = await Promise.all([page.waitForEvent("download", { timeout: 40_000 * slow }), page.getByRole("button", { name: "Save picture" }).click()]);
  const { readFileSync } = await import("node:fs");
  const png = readFileSync(await file.path());
  expect(png.readUInt32BE(16)).toBeGreaterThan(1440);
  // An empty picture of this size compresses to a few kilobytes.
  expect(png.length).toBeGreaterThan(1_000_000);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: "Layers", exact: true })).toBeVisible();
  expect(problems).toEqual([]);
});
