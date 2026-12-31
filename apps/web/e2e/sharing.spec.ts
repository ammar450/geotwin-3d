import { readFileSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";
import { lighten, slow } from "./slow";

// Uses the example project of a new organization.
test.describe.configure({ mode: "serial" });
let page: Page;
let project = "";
const mail = `e2e-s${Date.now()}@example.com`;

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage();
  await lighten(page);
});
test.afterAll(() => page.close());

test("shows the state of the project at a glance", async () => {
  await page.goto("/login");
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Your name").fill("Test Owner");
  await page.getByLabel("Organization").fill("Sharing Works");
  await page.getByLabel("Email").fill(mail);
  await page.getByLabel("Password").fill("a long test password");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("link", { name: /Example: Dresden/ }).first().click();
  await page.waitForURL(/\/p\/[0-9a-f-]{36}/);
  project = page.url().split("/").pop()!;
  const headers = { "X-GeoTwin": "1" };
  const geometry = { type: "Point", coordinates: [13.7337, 51.0531, 110.6] };
  const made = await page.request.post(`/api/projects/${project}/assets`, { headers, data: { code: "T-1", name: "Test gate", condition: "poor", next_inspection_on: "2020-01-01", geometry } });
  expect(made.status()).toBe(201);
  // The example data are still being imported. The view opens on them once they are there.
  const states = async () => ((await (await page.request.get(`/api/projects/${project}/datasets`)).json()) as { status: string }[]).map((d) => d.status);
  await expect.poll(async () => [...new Set(await states())], { timeout: 45_000 * slow }).toEqual(["ready"]);
  await page.reload();
  await page.getByRole("button", { name: "Overview", exact: true }).click();
  await expect(page.getByText("Overdue inspections (1)")).toBeVisible();
  await page.getByRole("button", { name: /Test gate/ }).click();
  await expect(page.getByRole("complementary", { name: "Details" })).toContainText("Test gate");
});

test("gives a GIS program read access with a key", async ({ playwright, baseURL }) => {
  await page.getByRole("button", { name: "Project settings" }).click();
  await page.getByText("Connect QGIS or ArcGIS").click();
  await page.getByLabel("Name of the new key").fill("QGIS");
  await page.getByRole("button", { name: "Create key" }).click();
  const password = await page.getByLabel("Access key", { exact: true }).inputValue();
  const address = await page.getByLabel("Address").inputValue();
  expect(address).toBe(`${new URL(baseURL!).origin}/api/ogc/${project}`);
  const gis = await playwright.request.newContext();
  expect((await gis.get(address)).status()).toBe(401);
  const Authorization = `Basic ${Buffer.from(`qgis:${password}`).toString("base64")}`;
  // Follow the links as a GIS program does: they must be right behind the gateway too.
  type Doc = { links: { rel: string; href: string }[]; collections?: Doc[]; id?: string };
  const get = async (url: string) => (await (await gis.get(url, { headers: { Authorization } })).json()) as Doc;
  const layers = await get((await get(address)).links.find((l) => l.rel === "data")!.href);
  const assets = layers.collections!.find((c) => c.id === "assets")!;
  const found = (await get(assets.links.find((l) => l.rel === "items")!.href)) as unknown as { features: { properties: { name: string } }[] };
  expect(found.features.map((f) => f.properties.name)).toContain("Test gate");
  await gis.dispose();
  await page.keyboard.press("Escape");
});

test("records a video that plays", async ({ browser }) => {
  await page.getByRole("button", { name: "View", exact: true }).click();
  await page.getByRole("button", { name: "Presentation view" }).click();
  await page.waitForFunction(() => "__geotwin3d" in window);
  await page.getByRole("button", { name: "Fly around" }).click();
  await page.getByRole("button", { name: "Record video" }).click();
  await page.waitForTimeout(4000 * slow);
  await page.screenshot({ path: test.info().outputPath("recording.png") });
  const saved = page.waitForEvent("download", { timeout: 30_000 * slow });
  await page.getByRole("button", { name: /Stop and save/ }).click();
  const file = await saved;
  const kind = file.suggestedFilename().split(".").pop()!;
  const data = readFileSync(await file.path()).toString("base64");
  await file.saveAs(test.info().outputPath(`video.${kind}`));
  // An empty page: the policy of the application itself allows no foreign media.
  const player = await browser.newPage();
  const seen = await player.evaluate(
    async ([d, k]) => {
      const v = document.createElement("video");
      v.muted = true;
      v.src = URL.createObjectURL(await (await fetch(`data:video/${k};base64,${d}`)).blob());
      await new Promise((ok, no) => ((v.onloadeddata = ok), (v.onerror = () => no(new Error(v.error?.message ?? "does not play")))));
      await v.play();
      await new Promise((r) => setTimeout(r, 1500));
      const c = new OffscreenCanvas(80, 60).getContext("2d")!;
      c.drawImage(v, 0, 0, 80, 60);
      const p = c.getImageData(0, 0, 80, 60).data;
      const colours = new Set<number>();
      for (let i = 0; i < p.length; i += 4) colours.add(((p[i]! >> 4) << 8) | ((p[i + 1]! >> 4) << 4) | (p[i + 2]! >> 4));
      return { width: v.videoWidth, time: v.currentTime, colours: colours.size };
    },
    [data, kind] as const,
  );
  await player.close();
  expect(seen.width).toBeGreaterThan(600);
  expect(seen.time).toBeGreaterThan(0.5);
  expect(seen.colours).toBeGreaterThan(20);
  await page.keyboard.press("Escape");
});

test("invites a person with a link", async ({ browser }) => {
  await page.goto("/projects");
  await page.getByRole("button", { name: "Manage members" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Second Person");
  await page.getByLabel("Email").fill(`e2e-i${Date.now()}@example.com`);
  await page.getByRole("button", { name: "Add member" }).click();
  const link = await page.getByLabel("Link", { exact: true }).inputValue();
  const other = await (await browser.newContext()).newPage();
  await other.goto(link);
  await expect(other.getByRole("heading", { name: "Join Sharing Works" })).toBeVisible();
  await other.getByLabel("Password").fill("their own password");
  await other.getByRole("button", { name: "Create account" }).click();
  await expect(other.getByRole("link", { name: /Example: Dresden/ })).toBeVisible();
  await other.context().close();
});
