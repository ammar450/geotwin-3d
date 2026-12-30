import { readFileSync } from "node:fs";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import type { ReactElement } from "react";
import { describe, expect, it, vi } from "vitest";
import { Chart } from "@/components/Chart";
import { DrawBar } from "@/components/Bars";
import { ProjectContext } from "@/lib/queries";
import { useStore } from "@/lib/store";
import type { Project, Role } from "@/lib/types";
import { AnalysisPanel, FORMS, missing, ResultView, startValues } from "@/panels/AnalysisPanel";
import { AssetsPanel } from "@/panels/AssetsPanel";
import { LayersPanel } from "@/panels/LayersPanel";

type Routes = Record<string, unknown>;
const calls: { url: string; method: string; body: unknown }[] = [];
const asset = { id: "a1", code: "P-1", name: "Pump", condition: "poor", type_id: null, attributes: {}, revision: 3, geometry: null };
const cloud = { id: "d1", name: "Scan", kind: "pointcloud", format: "laz", status: "ready", version: 1, capabilities: ["profile", "change"], meta: { points: 1200, classes: { "2": 10, "6": 4 } }, render: { bounds: [13, 51, 100, 13.1, 51.1, 120], properties: ["Elevation", "Classification"] }, vertical_datum: "unknown", vertical_offset_m: 0, synthetic: false };
const defaults: Routes = {
  datasets: [cloud],
  layers: [{ id: "l1", dataset_id: "d1", name: "Scan", visible: true, opacity: 1, position: 0, style: {} }],
  assets: { total: 1, items: [asset] },
  "assets.geojson": { type: "FeatureCollection", features: [] },
  "analysis/tools": [{ key: "profile", label: "Surface profile", description: "Heights along a line", interactive: false, available: true, capability: "profile" }, { key: "volume", label: "Volume", description: "", interactive: false, available: false, capability: "volume" }],
};

function show(ui: ReactElement, role: Role = "editor", routes: Routes = {}) {
  calls.length = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input).replace("/api/projects/p1/", "");
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: typeof init?.body === "string" ? JSON.parse(init.body) : init?.body });
    const all = { ...defaults, ...routes };
    const key = `${method} ${url}` in all ? `${method} ${url}` : url.split("?")[0]!;
    const found = all[key];
    if (found instanceof Response) return found.clone();
    return new Response(JSON.stringify(found ?? (method === "GET" ? [] : {})));
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const project = { id: "p1", name: "P", role, metric_epsg: 25833 } as Project;
  return render(
    <QueryClientProvider client={client}>
      <ProjectContext value={project}>{ui}</ProjectContext>
    </QueryClientProvider>,
  );
}
const accessible = async (el: Element) => {
  const r = await axe.run(el, { rules: { "color-contrast": { enabled: false }, region: { enabled: false } } });
  expect(r.violations.map((v) => `${v.id}: ${v.nodes[0]?.html}`)).toEqual([]);
};

describe("layers", () => {
  it("hides a layer and can undo it", async () => {
    const { container } = show(<LayersPanel onUpload={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: "Hide Scan" }));
    await waitFor(() => expect(useStore.getState().past).toHaveLength(1));
    await useStore.getState().undo();
    expect(calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([{ visible: false }, { visible: true }]);
    await accessible(container);
  });
  it("filters classes", async () => {
    show(<LayersPanel onUpload={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: "Settings of Scan" }));
    await userEvent.click(screen.getByRole("checkbox", { name: /Building/ }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ style: { hidden_classes: [6] } }));
  });
  it("offers viewers nothing they may not do", async () => {
    show(<LayersPanel onUpload={() => {}} />, "viewer");
    expect(await screen.findByRole("button", { name: "Hide Scan" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Import" })).toBeNull();
  });
  it("asks for a location instead of guessing one", async () => {
    show(<LayersPanel onUpload={() => {}} />, "editor", { datasets: [{ ...cloud, status: "needs_crs", render: {} }] });
    expect(await screen.findByText(/Needs a location/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Locate" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Zoom to Scan" })).toBeDisabled();
  });
});

describe("assets", () => {
  it("sends filters to the server", async () => {
    const { container } = show(<AssetsPanel />);
    await screen.findByText("Pump");
    await userEvent.selectOptions(screen.getByLabelText("Filter by condition"), "poor");
    await waitFor(() => expect(calls.at(-1)?.url).toContain("condition=poor"));
    await accessible(container);
  });
  it("shows the server's reason when a table is refused", async () => {
    show(<AssetsPanel />, "editor", { "POST assets/import": new Response(JSON.stringify({ detail: { message: "Nothing was imported", errors: ["Row 2: unknown condition"] } }), { status: 422 }) });
    await screen.findByText("Pump");
    await userEvent.upload(screen.getByLabelText("Asset table"), new File(["x"], "a.csv", { type: "text/csv" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Nothing was imported: Row 2: unknown condition");
  });
});

describe("analysis", () => {
  it("matches the parameters of every server tool", () => {
    // Written by the backend test suite, so the two cannot drift apart.
    const schema = JSON.parse(readFileSync("../../packages/contracts/tools.json", "utf8")) as Record<string, { required: string[]; properties: string[] }>;
    expect(Object.keys(FORMS).sort()).toEqual(Object.keys(schema).sort());
    for (const [tool, s] of Object.entries(schema)) {
      const keys = FORMS[tool]!.map((f) => f.key);
      expect(s.properties, tool).toEqual(expect.arrayContaining(keys));
      expect(keys, tool).toEqual(expect.arrayContaining(s.required));
    }
  });
  it("knows what is still missing", () => {
    const form = FORMS.volume!;
    expect(missing(form, startValues(form)).map((f) => f.key)).toEqual(["dataset_id", "area"]);
    expect(missing(form, { ...startValues(form), dataset_id: "d", area: {} })).toEqual([]);
  });
  it("disables unavailable tools and runs a complete request", async () => {
    show(<AnalysisPanel />, "editor", { "POST analysis/profile": { job: { id: "j1" } } });
    await screen.findByRole("option", { name: "Surface profile" });
    expect(screen.getByRole("option", { name: /Volume.*not available/ })).toBeDisabled();
    await userEvent.selectOptions(screen.getByLabelText("Tool"), "profile");
    expect(screen.getByRole("button", { name: "Run" })).toBeDisabled();
    await userEvent.click(await screen.findByRole("checkbox", { name: "Scan" }));
    await userEvent.click(screen.getByRole("button", { name: "Draw" }));
    const { addPoint, finishDrawing } = useStore.getState();
    addPoint([13, 51, 0]);
    addPoint([13.1, 51, 0]);
    finishDrawing();
    await userEvent.click(await screen.findByRole("button", { name: "Run" }));
    await waitFor(() => expect(calls.find((c) => c.url === "analysis/profile")?.body).toMatchObject({ params: { dataset_ids: ["d1"], half_width_m: 0.5, line: { type: "LineString", coordinates: [[13, 51, 0], [13.1, 51, 0]] } } }));
  });
  it("shows values with units and states the limits", () => {
    const r = { id: "r", tool: "volume", name: "Pile", params: {}, values: { net_m3: 1214.7 }, warnings: ["No survey accuracy recorded"], artifacts: {}, table: null, series: null, overlay: null, provenance: {} };
    show(<ResultView result={r as never} />);
    expect(screen.getByText("1,214.7 m³")).toBeVisible();
    expect(screen.getByText("No survey accuracy recorded")).toBeVisible();
  });
  it("draws gaps as gaps", () => {
    const { container } = render(<Chart series={{ kind: "line", x_label: "m", y_label: "h", lines: [{ name: "a", x: [0, 1, 2, 3], y: [1, 2, null, 4] }] }} />);
    expect(container.querySelector("path")!.getAttribute("d")!.match(/M/g)).toHaveLength(2);
  });
});

describe("measuring", () => {
  it("asks the server and warns about missing heights", async () => {
    show(<DrawBar />, "editor", { "POST measure": { length_3d_m: 30.25, crs: "EPSG:25833" } });
    const s = useStore.getState();
    s.set({ mode: "2d" });
    s.draw("distance");
    s.addPoint([13, 51, 0]);
    s.addPoint([13.1, 51, 0]);
    s.finishDrawing();
    const box = await screen.findByRole("status");
    expect(await within(box).findByText("30.25 m")).toBeVisible();
    expect(within(box).getByText(/have no height/)).toBeVisible();
  });
});
