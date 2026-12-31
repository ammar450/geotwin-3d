import { join } from "node:path";
import { readFileSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";
import { lighten, slow } from "./slow";

const data = process.env.GEOTWIN_FIXTURES ?? join(__dirname, "../../../datasets/generated");
const truth = JSON.parse(readFileSync(join(data, "truth.json"), "utf8"));
const shots = process.env.GEOTWIN_SCREENSHOTS;

test.describe.configure({ mode: "serial" });
let page: Page;
const problems: string[] = [];

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage();
  await lighten(page);
  page.on("pageerror", (e) => problems.push(`page error: ${e.message}`));
  page.on("console", (m) => m.type() === "error" && problems.push(m.text()));
});
test.afterAll(() => page.close());

const shot = async (name: string) => {
  if (!shots) return;
  await page.waitForTimeout(1500);
  await page.screenshot({ path: join(shots, `${name}.png`) });
};
const panel = async (name: string) => {
  const b = page.getByRole("navigation", { name: "Panels" }).getByRole("button", { name: new RegExp(name) });
  if ((await b.getAttribute("aria-pressed")) !== "true") await b.click();
};

/** Waits until every 3D tile needed for the current view has been drawn. */
const settled = () =>
  page.waitForFunction(() => {
    type T = { tilesLoaded: boolean };
    const g = (window as unknown as { __geotwin3d?: { tilesets: Map<string, T> } }).__geotwin3d;
    return !!g && g.tilesets.size > 0 && [...g.tilesets.values()].every((t) => t.tilesLoaded);
  }, null, { timeout: 60_000 * slow });

async function importFile(file: string, options: { survey?: string } = {}) {
  await panel("Layers");
  await page.getByRole("button", { name: "Import", exact: true }).click();
  const d = page.getByRole("dialog", { name: "Import data" });
  await d.getByLabel("File").setInputFiles(join(data, file));
  await d.getByLabel("Name").fill(file.replace(/\..*/, ""));
  if (options.survey) await d.getByLabel("Survey").selectOption({ label: options.survey });
  await d.getByLabel("Synthetic data, not a real measurement").check();
  await d.getByRole("button", { name: "Import" }).click();
  await expect(d).toBeHidden();
  await panel("Layers");
  await expect(page.getByRole("listitem").filter({ hasText: file.replace(/\..*/, "") }).filter({ hasText: "synthetic" })).toContainText(/LAS|LAZ|GEOTIFF|IFC/i, { timeout: 60_000 * slow });
}

test("creates an account and a project", async () => {
  await page.goto("/");
  await expect(page).toHaveURL(/login/);
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Your name").fill("Test Engineer");
  await page.getByLabel("Organization").fill("Synthetic Works");
  await page.getByLabel("Email").fill(`e2e-${Date.now()}@example.com`);
  await page.getByLabel("Password").fill("a long test password");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("button", { name: "New project" }).click();
  await page.getByRole("textbox", { name: "Name" }).fill("Synthetic yard");
  await page.getByLabel("Engineering coordinate system").fill("25833");
  await page.getByRole("button", { name: /25833 ETRS89/ }).click();
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByRole("heading", { name: "Synthetic yard" })).toBeVisible();
  await expect(page.getByText("No data yet")).toBeVisible();
});

test("records two surveys and imports their point clouds", async () => {
  for (const [name, date] of [["Spring", "2024-04-01"], ["Autumn", "2024-10-01"]] as const) {
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const d = page.getByRole("dialog", { name: "Add survey" });
    await d.getByLabel("Name").fill(name);
    await d.getByLabel("Date of capture").fill(date);
    await d.getByLabel("Accuracy").fill("0.015");
    await d.getByRole("button", { name: "Add survey" }).click();
    await expect(d).toBeHidden();
  }
  await importFile("yard-before.laz", { survey: "Spring (2024-04-01)" });
  await importFile("yard-after.laz", { survey: "Autumn (2024-10-01)" });
  await settled();
  await shot("point-cloud");
});

test("shows the same place in 2D and 3D", async () => {
  await page.keyboard.press("3");
  await expect(page.getByTestId("view-2d")).toBeVisible();
  await page.waitForFunction(() => "__geotwin2d" in window);
  await page.keyboard.press("f");
  await page.waitForTimeout(2000);
  const [lon, lat] = await page.evaluate(() => {
    const c = (window as unknown as { __geotwin2d: { getCenter(): { lng: number; lat: number } } }).__geotwin2d.getCenter();
    return [c.lng, c.lat];
  });
  const b = await page.evaluate(async () => {
    const id = location.pathname.split("/").pop();
    const d = await (await fetch(`/api/projects/${id}/datasets`)).json();
    return d[0].render.bounds as number[];
  });
  expect(lon).toBeGreaterThan(b[0]!);
  expect(lon).toBeLessThan(b[3]!);
  expect(lat).toBeGreaterThan(b[1]!);
  expect(lat).toBeLessThan(b[4]!);
  await shot("split-view");
  await page.keyboard.press("2");
});

test("imports assets and finds them by search", async () => {
  await panel("Assets");
  await page.getByLabel("Asset table").setInputFiles(join(data, "assets.csv"));
  await expect(page.getByText("3 created, 0 updated")).toBeVisible();
  await page.getByLabel("Search assets").fill("gate");
  await expect(page.getByRole("button", { name: /GATE-1/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /PILE-1/ })).toBeHidden();
  await page.getByLabel("Search assets").fill("");
});

test("places a new asset by clicking in the 3D view", async () => {
  await page.getByRole("button", { name: "New", exact: true }).click();
  const d = page.getByRole("dialog", { name: "New asset" });
  await d.getByLabel("Code").fill("LAMP-1");
  await d.getByLabel("Name").fill("Lamp post");
  await d.getByRole("button", { name: "Set point on map" }).click();
  await page.getByTestId("view-3d").click({ position: { x: 380, y: 420 } });
  await expect(d.getByText("Point set")).toBeVisible();
  await expect(d.getByLabel("Code")).toHaveValue("LAMP-1");
  await d.getByRole("button", { name: "Create asset" }).click();
  await expect(page.getByRole("complementary", { name: "Details" })).toContainText("LAMP-1 Lamp post");
});

test("undoes an edit", async () => {
  const details = page.getByRole("complementary", { name: "Details" });
  await details.getByRole("button", { name: "Edit" }).click();
  await page.getByRole("dialog").getByLabel("Condition").selectOption("good");
  await page.getByRole("dialog").getByRole("button", { name: "Save" }).click();
  await expect(details.locator("dd").filter({ hasText: /^good$/ })).toBeVisible();
  await page.getByRole("button", { name: "Undo edit of LAMP-1" }).click();
  await expect(details.locator("dd").filter({ hasText: /^unknown$/ })).toBeVisible();
});

test("measures a distance on the ground", async () => {
  await page.getByRole("button", { name: "Measure distance" }).click();
  const v = page.getByTestId("view-3d");
  await v.click({ position: { x: 300, y: 450 } });
  await v.click({ position: { x: 420, y: 450 } });
  await page.getByRole("button", { name: "Finish" }).click();
  const box = page.getByRole("status").filter({ hasText: "Accuracy is limited" });
  await expect(box).toContainText(/\d m/);
  await box.getByLabel("Name of the measurement").fill("Across the yard");
  await box.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Measurement saved")).toBeVisible();
});

test("inspects an asset, records a defect and verifies the repair", async () => {
  await panel("Assets");
  await page.getByRole("button", { name: /GATE-1/ }).click();
  const details = page.getByRole("complementary", { name: "Details" });
  await details.getByRole("button", { name: "New inspection" }).click();
  let d = page.getByRole("dialog");
  await d.getByLabel("Title").fill("Yearly check");
  await d.getByRole("button", { name: "Create inspection" }).click();
  await d.getByRole("button", { name: "In progress" }).click();
  await d.getByRole("button", { name: "Add defect" }).click();
  await d.getByLabel("Title").fill("Hinge worn");
  await d.getByLabel("Severity").selectOption("high");
  await d.getByLabel("Length (mm)").fill("35");
  await d.getByRole("button", { name: "Save defect" }).click();
  await expect(d.getByText("Hinge worn")).toBeVisible();
  await d.getByLabel("Condition found").selectOption("poor");
  await d.getByLabel("Notes").fill("Replace within a month.");
  await d.getByRole("button", { name: "Save", exact: true }).click();
  await d.getByRole("button", { name: "Completed" }).click();
  await d.getByRole("button", { name: "Approved" }).click();
  await expect(d.getByText("Status: Approved")).toBeVisible();
  await d.getByRole("button", { name: "Create PDF report" }).click();
  const link = await d.getByRole("link", { name: "Open PDF report" }).getAttribute("href");
  const pdf = await page.request.get(link!);
  expect((await pdf.body()).subarray(0, 5).toString()).toBe("%PDF-");
  await shot("inspection");
  await d.getByRole("button", { name: /Hinge worn/ }).click();
  d = page.getByRole("dialog", { name: "Hinge worn" });
  await d.getByRole("button", { name: "Create task" }).click();
  d = page.getByRole("dialog", { name: "New maintenance task" });
  await d.getByLabel("Assigned to").selectOption({ label: "Test Engineer" });
  await d.getByLabel("Due").fill("2099-01-01");
  await d.getByRole("button", { name: "Save task" }).click();
  await expect(d).toBeHidden();
  await page.keyboard.press("Escape");
  await panel("Inspect");
  await page.getByRole("tab", { name: /tasks/ }).click();
  const row = page.getByRole("button", { name: /Repair: Hinge worn.*due/ }).first();
  const step = async (name: string, before?: () => Promise<void>) => {
    await row.click();
    const t = page.getByRole("dialog", { name: "Repair: Hinge worn" });
    await before?.();
    await t.getByRole("button", { name }).click();
    await expect(t).toBeHidden();
  };
  await step("In progress");
  await step("Resolved", () => page.getByRole("dialog").getByLabel("What was done").fill("Hinge replaced"));
  await step("Verified");
  await expect(row).toContainText("Verified");
});

test("compares the two surveys", async () => {
  await panel("Analysis");
  await page.getByLabel("Tool", { exact: true }).selectOption("cloud_change");
  await page.getByLabel("Before", { exact: true }).selectOption({ label: "yard-before" });
  await page.getByLabel("After", { exact: true }).selectOption({ label: "yard-after" });
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await page.getByRole("button", { name: "Show result" }).click({ timeout: 90_000 * slow });
  const details = page.getByRole("complementary", { name: "Details" });
  await expect(details).toContainText("not a finding of damage");
  await settled();
  await shot("change-detection");
});

test("computes the volume difference that the scene was built with", async () => {
  await importFile("yard-before-dtm.tif");
  await importFile("yard-after-dtm.tif");
  await panel("Analysis");
  await page.getByLabel("Tool", { exact: true }).selectOption("cut_fill");
  await page.getByLabel("Before", { exact: true }).selectOption({ label: "yard-before-dtm" });
  await page.getByLabel("After", { exact: true }).selectOption({ label: "yard-after-dtm" });
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await page.getByRole("button", { name: "Show result" }).click({ timeout: 60_000 * slow });
  const value = page.locator("dt", { hasText: /^Fill$/ }).first().locator("xpath=following-sibling::dd[1]");
  const m3 = Number((await value.innerText()).replace(/[^\d.]/g, ""));
  expect(Math.abs(m3 - truth.stockpile_growth_m3)).toBeLessThan(truth.stockpile_growth_m3 * 0.005);
});

test("selects a building part and registers it", async () => {
  await importFile("house.ifc");
  await page.getByRole("button", { name: "Zoom to house" }).click();
  await page.waitForTimeout(1500);
  await settled();
  await page.getByRole("button", { name: "house IFC" }).click();
  const details = page.getByRole("complementary", { name: "Details" });
  await details.getByLabel("Code prefix").fill("H-");
  await details.getByRole("button", { name: /Register all/ }).click();
  await expect(page.getByText("2 assets registered")).toBeVisible();
  await shot("model");
});

test("answers questions from project data", async () => {
  await panel("Ask");
  await page.getByRole("button", { name: "Show assets with overdue inspections" }).click();
  await expect(page.getByRole("button", { name: "Workshop" })).toBeVisible();
  await expect(page.getByText("No AI model is connected")).toBeVisible();
});

test("keeps everything after a reload", async () => {
  await page.reload();
  await panel("Assets");
  await expect(page.getByRole("button", { name: /LAMP-1/ })).toBeVisible();
  await panel("Analysis");
  await expect(page.getByRole("list").getByRole("button", { name: /Cut/i }).first()).toBeVisible();
  expect(problems.filter((p) => !/status of 4\d\d/.test(p))).toEqual([]);
});
