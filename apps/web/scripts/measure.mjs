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

const out = { viewport: "1440x900", projects: {} };
for (const [name, id] of projects) {
  let bytes = 0;
  const count = async (r) => {
    bytes += (await r.request().sizes().catch(() => ({ responseBodySize: 0 }))).responseBodySize;
  };
  page.on("requestfinished", (r) => r.response().then((x) => x && count(x)).catch(() => {}));
  const start = Date.now();
  await page.goto(`${url}/p/${id}`);
  await page.waitForFunction(() => {
    const g = window.__geotwin3d;
    return g && g.tilesets.size > 0 && [...g.tilesets.values()].every((t) => t.tilesLoaded);
  }, null, { timeout: 60_000 });
  const ready = Date.now() - start;
  if (shots) {
    await page.waitForTimeout(2000);
    await page.screenshot({ path: `${shots}/${name}.png` });
  }
  const drawn = await page.evaluate(async () => {
    const g = window.__geotwin3d;
    const scene = g.widget.scene;
    const gl = scene.canvas.getContext("webgl2");
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    // Moves the camera for ten seconds and records the time between frames that were really drawn.
    const times = [];
    let last = 0;
    const off = scene.postRender.addEventListener(() => {
      const now = performance.now();
      if (last) times.push(now - last);
      last = now;
    });
    const end = performance.now() + 10_000;
    while (performance.now() < end) {
      scene.camera.moveRight(scene.camera.positionCartographic.height * 0.002);
      scene.requestRender();
      await new Promise(requestAnimationFrame);
    }
    off();
    times.sort((a, b) => a - b);
    const at = (q) => times[Math.min(times.length - 1, Math.floor(times.length * q))];
    return {
      renderer: gl.getParameter(info.UNMASKED_RENDERER_WEBGL),
      frames: times.length,
      fps_median: +(1000 / at(0.5)).toFixed(1),
      fps_slowest_5_percent: +(1000 / at(0.95)).toFixed(1),
      js_heap_mb: Math.round((performance.memory?.usedJSHeapSize ?? 0) / 1e6),
      tiles_gpu_mb: Math.round([...g.tilesets.values()].reduce((s, t) => s + t.totalMemoryUsageInBytes, 0) / 1e6),
    };
  });
  const { renderer, ...rest } = drawn;
  out.renderer = renderer;
  out.projects[name] = { ready_ms: ready, transferred_mb: +(bytes / 1e6).toFixed(1), ...rest };
  page.removeAllListeners("requestfinished");
}
out.errors = [...new Set(errors)].slice(0, 10);
await browser.close();
console.log(JSON.stringify(out, null, 1));
