// Opens projects in a real browser, shows each visualization mode and records what was drawn.
//   GEOTWIN_PASSWORD=... node scripts/modes.mjs --email you@example.org --shots folder [--gpu] [--quality ultra] projectId:mode[:near] ...
// `near` moves the camera closer. Prints one JSON line per view.
import { chromium } from "@playwright/test";

const args = process.argv.slice(2);
const take = (flag) => {
  const i = args.indexOf(flag);
  return i < 0 ? undefined : args.splice(i, 2)[1];
};
const [email, shots, quality = "balanced", url = "http://localhost:3080"] = ["--email", "--shots", "--quality", "--url"].map(take);
const gpu = args.includes("--gpu");
const browser = await chromium.launch({ headless: !gpu });
const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => m.type() === "error" && errors.push(m.text().slice(0, 300)));
page.on("response", (r) => r.status() >= 400 && errors.push(`${r.status()} ${r.url().slice(0, 160)}`));
await page.goto(`${url}/login`);
await page.getByLabel("Email").fill(email);
await page.getByLabel("Password").fill(process.env.GEOTWIN_PASSWORD);
await page.getByRole("button", { name: "Sign in", exact: true }).click();
await page.waitForURL("**/projects");
await page.evaluate((q) => localStorage.setItem("geotwin.display", JSON.stringify({ quality: q })), quality);

const calm = async (limit = 40_000) => {
  const start = Date.now();
  let since = Date.now();
  while (Date.now() - start < limit && Date.now() - since < 1200) {
    const busy = await page.evaluate(() => {
      const g = window.__geotwin3d;
      if (!g) return true;
      const at = g.widget.camera.positionWC.toString();
      const moved = window.__at !== at;
      window.__at = at;
      g.widget.scene.requestRender();
      return moved || !g.widget.scene.globe.tilesLoaded || [...g.tilesets.values()].some((t) => t.show && !t.tilesLoaded);
    });
    if (busy) since = Date.now();
    await page.waitForTimeout(150);
  }
  return Date.now() - start - 1200;
};
let open = "";
for (const view of args.filter((a) => !a.startsWith("--"))) {
  const [id, mode, near] = view.split(":");
  const start = Date.now();
  if (open !== id) {
    await page.goto(`${url}/p/${id}`);
    open = id;
    await page.getByRole("button", { name: "View", exact: true }).click();
    console.log(JSON.stringify({ project: id, first_load_ms: await calm() }));
  }
  await page.getByLabel("Show", { exact: true }).selectOption(mode);
  if (near)
    await page.evaluate((k) => {
      const c = window.__geotwin3d.widget.camera;
      const r = Math.max(...[...window.__geotwin3d.tilesets.values()].map((t) => t.boundingSphere.radius), 5);
      c.moveForward(r * k);
    }, Number(near) || 0.8);
  await page.waitForTimeout(400);
  const ready = await calm();
  await page.waitForTimeout(500);
  const name = `${mode}${near ? "-near" : ""}${quality === "balanced" ? "" : `-${quality}`}`;
  await page.screenshot({ path: `${shots}/${name}.png` });
  const m = await page.evaluate(async () => {
    const { widget: w, tilesets } = window.__geotwin3d;
    const times = [];
    let last = 0;
    const off = w.scene.postRender.addEventListener(() => {
      const n = performance.now();
      if (last) times.push(n - last);
      last = n;
    });
    const end = performance.now() + 3000;
    for (let i = 0; performance.now() < end; i++) {
      w.camera.lookRight(i % 40 < 20 ? 0.003 : -0.003);
      w.scene.requestRender();
      await new Promise(requestAnimationFrame);
    }
    off();
    times.sort((a, b) => a - b);
    const gl = w.canvas.getContext("webgl2");
    return {
      fps: +(1000 / times[times.length >> 1]).toFixed(1),
      tiles_gpu_mb: Math.round([...tilesets.values()].reduce((n, t) => n + t.totalMemoryUsageInBytes, 0) / 1e6),
      canvas: `${w.canvas.width}x${w.canvas.height}`,
      renderer: gl.getParameter(gl.getExtension("WEBGL_debug_renderer_info").UNMASKED_RENDERER_WEBGL).slice(0, 60),
    };
  });
  console.log(JSON.stringify({ view: name, ready_ms: ready, total_ms: Date.now() - start, ...m, notice: await page.locator("[role=alert]").allInnerTexts() }));
}
console.log("errors", JSON.stringify([...new Set(errors)].slice(0, 12)));
await browser.close();
