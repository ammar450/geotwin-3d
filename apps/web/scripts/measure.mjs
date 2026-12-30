// Measures loading and drawing of projects in a real browser, and can save screenshots.
//   GEOTWIN_PASSWORD=... node scripts/measure.mjs --email you@example.org [--shots folder] [--gpu] name=projectId ...
// Prints one JSON object. Frame rates only mean something together with the renderer it reports.
import { chromium } from "@playwright/test";

const args = process.argv.slice(2);
const take = (flag) => {
  const i = args.indexOf(flag);
  return i < 0 ? undefined : args.splice(i, 2)[1];
};
const email = take("--email");
const shots = take("--shots");
const url = take("--url") ?? "http://localhost:3080";
const gpu = args.includes("--gpu");
const projects = args.filter((a) => a.includes("=")).map((a) => a.split("="));

// Headless Chromium draws in software; a visible window uses the graphics card.
const browser = await chromium.launch({ headless: !gpu });
const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));

await page.goto(`${url}/login`);
await page.getByLabel("Email").fill(email);
await page.getByLabel("Password").fill(process.env.GEOTWIN_PASSWORD);
await page.getByRole("button", { name: "Sign in", exact: true }).click();
await page.waitForURL("**/projects");

// The view counts as loaded once every tile has been there for a while and the camera is at rest.
// Without that wait, the empty view before the opening flight would count as loaded.
const HOLD = 1500;
const settled = () =>
  page.waitForFunction((hold) => {
    const g = window.__geotwin3d;
    const at = g?.widget.camera.positionWC.toString();
    const done = g && g.tilesets.size > 0 && [...g.tilesets.values()].every((t) => t.tilesLoaded);
    if (!done || window.__at !== at) window.__since = performance.now();
    window.__at = at;
    return performance.now() - window.__since > hold;
  }, HOLD, { timeout: 60_000 });

/** Sways the camera for five seconds and records the time between frames that were really drawn. */
const frames = async () => {
  const g = window.__geotwin3d;
  const scene = g.widget.scene;
  const times = [];
  let last = 0;
  const off = scene.postRender.addEventListener(() => {
    const now = performance.now();
    if (last) times.push(now - last);
    last = now;
  });
  const start = performance.now();
  for (let i = 0; performance.now() - start < 5000; i++) {
    scene.camera.lookRight(i % 40 < 20 ? 0.004 : -0.004);
    scene.requestRender();
    await new Promise(requestAnimationFrame);
  }
  off();
  times.sort((a, b) => a - b);
  const at = (q) => times[Math.min(times.length - 1, Math.floor(times.length * q))];
  const points = [...g.tilesets.values()].reduce((n, t) => n + (t.statistics?.numberOfPointsSelected ?? 0), 0);
  return { points_drawn: points, fps_median: +(1000 / at(0.5)).toFixed(1), fps_slowest_5_percent: +(1000 / at(0.95)).toFixed(1) };
};

const out = { viewport: "1440x900", projects: {} };
for (const [name, id] of projects) {
  let bytes = 0;
  const count = async (r) => {
    bytes += (await r.request().sizes().catch(() => ({ responseBodySize: 0 }))).responseBodySize;
  };
  page.on("requestfinished", (r) => r.response().then((x) => x && count(x)).catch(() => {}));
  const start = Date.now();
  await page.goto(`${url}/p/${id}`);
  await settled();
  const ready = Date.now() - start - HOLD;
  if (shots) {
    await page.waitForTimeout(2000);
    await page.screenshot({ path: `${shots}/${name}.png` });
  }
  const overview = await page.evaluate(frames);
  // Close up, so that detailed tiles are drawn as well.
  await page.evaluate(() => {
    const c = window.__geotwin3d.widget.scene.camera;
    const height = Math.min(...[...window.__geotwin3d.tilesets.values()].map((t) => t.boundingSphere.radius));
    c.moveForward(height * 1.4);
  });
  const t = Date.now();
  await settled();
  const detail = { ready_ms: Date.now() - t - HOLD, ...(await page.evaluate(frames)) };
  const memory = await page.evaluate(() => ({
    js_heap_mb: Math.round((performance.memory?.usedJSHeapSize ?? 0) / 1e6),
    tiles_gpu_mb: Math.round([...window.__geotwin3d.tilesets.values()].reduce((n, x) => n + x.totalMemoryUsageInBytes, 0) / 1e6),
  }));
  out.renderer = await page.evaluate(() => {
    const gl = window.__geotwin3d.widget.scene.canvas.getContext("webgl2");
    return gl.getParameter(gl.getExtension("WEBGL_debug_renderer_info").UNMASKED_RENDERER_WEBGL);
  });
  out.projects[name] = { overview: { ready_ms: ready, ...overview }, detail, transferred_mb: +(bytes / 1e6).toFixed(1), ...memory };
  page.removeAllListeners("requestfinished");
}
out.errors = [...new Set(errors)].slice(0, 10);
await browser.close();
console.log(JSON.stringify(out, null, 1));
