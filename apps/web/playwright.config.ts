import { defineConfig, devices } from "@playwright/test";
import { slow, software } from "./e2e/slow";

/** Runs against a started application: GEOTWIN_URL, or the development server. */
export default defineConfig({
  testDir: "e2e",
  timeout: 60_000 * slow,
  expect: { timeout: 10_000 * slow },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.GEOTWIN_URL ?? "http://localhost:3100",
    actionTimeout: 15_000 * slow,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    viewport: { width: 1440, height: 900 },
    launchOptions: { args: [software ? "--use-angle=swiftshader" : "--use-angle=default", "--enable-webgl", "--ignore-gpu-blocklist"] },
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, channel: "chromium" } }],
});
