import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import type { ReactElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import OpenLink from "@/app/link/page";
import { ProjectContext, useDatasets } from "@/lib/queries";
import { useStore } from "@/lib/store";
import type { Project } from "@/lib/types";
import { record } from "@/map/record";
import { AccessKeys } from "@/panels/AccessKeys";
import { useJobWatcher } from "@/panels/JobsPanel";
import { OverviewPanel } from "@/panels/OverviewPanel";
import { MembersDialog } from "@/panels/SettingsDialog";
import { VideoButton } from "@/panels/ViewPanel";

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace, push: vi.fn() }) }));

const calls: { key: string; body: unknown }[] = [];
type Answer = [number, unknown];
function show(ui: ReactElement, routes: Record<string, Answer>) {
  calls.length = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${String(input).replace("/api/", "")}`;
    calls.push({ key, body: typeof init?.body === "string" ? JSON.parse(init.body) : null });
    const [status, data] = routes[key] ?? [200, []];
    return new Response(status === 204 ? null : JSON.stringify(data), { status });
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ProjectContext value={{ id: "p1", name: "P", role: "admin" } as Project}>{ui}</ProjectContext>
    </QueryClientProvider>,
  );
}
const accessible = async (el: Element) => {
  const r = await axe.run(el, { rules: { "color-contrast": { enabled: false }, region: { enabled: false } } });
  expect(r.violations.map((v) => `${v.id}: ${v.nodes[0]?.html}`)).toEqual([]);
};
afterEach(() => {
  useStore.getState().reset();
  location.hash = "";
});

const empty = { conditions: {}, defects: {}, tasks: {}, overdue_inspections: 0, overdue_tasks: 0, next: { inspections: [], tasks: [], defects: [] } };

describe("overview", () => {
  it("shows counts and opens an urgent item", async () => {
    const defect = { id: "x1", title: "Crack", severity: "critical", asset_id: "a1", asset_name: "Pier" };
    const o = { ...empty, conditions: { poor: 2, good: 5 }, defects: { critical: 7 }, next: { ...empty.next, defects: [defect] } };
    const { container } = show(<OverviewPanel />, { "GET projects/p1/overview": [200, o] });
    expect(await screen.findByText("Condition of 7 assets")).toBeVisible();
    expect(screen.getByText("High and critical defects (7)")).toBeVisible();
    expect(screen.getByText("The first 1 are shown.")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: /Crack/ }));
    expect(useStore.getState().selection).toEqual({ type: "defect", id: "x1" });
    await accessible(container);
  });
  it("says when nothing is urgent, and when there is nothing at all", async () => {
    show(<OverviewPanel />, { "GET projects/p1/overview": [200, { ...empty, conditions: { good: 1 } }] });
    expect(await screen.findByText(/Nothing is overdue/)).toBeVisible();
    show(<OverviewPanel />, { "GET projects/p1/overview": [200, empty] });
    expect(await screen.findByText(/No assets yet/)).toBeVisible();
  });
});

describe("access keys", () => {
  it("shows a new key once with the address", async () => {
    const { container } = show(<AccessKeys />, { "POST projects/p1/access-keys": [201, { key: "gtk_secret" }] });
    await userEvent.click(screen.getByText("Connect QGIS or ArcGIS"));
    await userEvent.type(screen.getByLabelText("Name of the new key"), "QGIS");
    await userEvent.click(screen.getByRole("button", { name: "Create key" }));
    expect(await screen.findByLabelText("Access key")).toHaveValue("gtk_secret");
    expect((screen.getByLabelText("Address") as HTMLInputElement).value).toMatch(/\/api\/ogc\/p1$/);
    await accessible(container);
  });
});

describe("members", () => {
  const fill = async () => {
    await userEvent.type(screen.getByLabelText("Name"), "Ada");
    await userEvent.type(screen.getByLabelText("Email"), "ada@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Add member" }));
  };
  it("gives a link to people without an account", async () => {
    show(<MembersDialog org="o1" onClose={() => {}} />, { "POST orgs/o1/invitations": [201, { token: "tok" }] });
    await fill();
    expect(((await screen.findByLabelText("Link")) as HTMLInputElement).value).toMatch(/\/link#tok$/);
  });
  it("adds people with an account directly", async () => {
    show(<MembersDialog org="o1" onClose={() => {}} />, { "POST orgs/o1/invitations": [409, { detail: "has an account" }], "POST orgs/o1/members": [201, {}] });
    await fill();
    await waitFor(() => expect(calls.some((c) => c.key === "POST orgs/o1/members")).toBe(true));
    expect(screen.queryByLabelText("Link")).toBeNull();
  });
});

describe("opening a link", () => {
  it("sets the password and never puts the secret into an address", async () => {
    location.hash = "#tok";
    const info = { kind: "invitation", email: "ada@example.com", name: "Ada", organization: "Works" };
    show(<OpenLink />, { "POST auth/link": [200, info], "POST auth/link/use": [200, {}] });
    expect(await screen.findByText("Join Works")).toBeVisible();
    await userEvent.type(screen.getByLabelText("Password"), "long enough 1");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/projects"));
    expect(calls.at(-1)?.body).toEqual({ token: "tok", password: "long enough 1" });
    expect(calls.every((c) => !c.key.includes("tok"))).toBe(true);
  });
  it("explains a used link", async () => {
    location.hash = "#old";
    show(<OpenLink />, { "POST auth/link": [404, { detail: "This link is not valid any more. Ask for a new one" }] });
    expect(await screen.findByText(/not valid any more/)).toBeVisible();
  });
});

describe("jobs", () => {
  it("notices a job that ended before it was seen running", async () => {
    const Watch = () => (useJobWatcher(), useDatasets(), null);
    const routes: Record<string, Answer> = { "GET projects/p1/jobs": [200, [{ id: "old", kind: "import", status: "failed" }]] };
    let client!: QueryClient;
    const Grab = () => ((client = useQueryClient()), null);
    show(<><Grab /><Watch /></>, routes);
    const reads = () => calls.filter((c) => c.key === "GET projects/p1/datasets").length;
    await waitFor(() => expect(calls.some((c) => c.key === "GET projects/p1/jobs")).toBe(true));
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(reads()).toBe(1);
    expect(useStore.getState().notice).toBeNull(); // old failures are not reported again
    routes["GET projects/p1/jobs"] = [200, [{ id: "new", kind: "import", status: "failed", error: "Damaged" }, { id: "old", kind: "import", status: "failed" }]];
    await client.invalidateQueries({ queryKey: ["p", "p1", "jobs"] });
    await waitFor(() => expect(reads()).toBe(2));
    expect(JSON.stringify(useStore.getState().notice)).toContain("Damaged");
  });
});

describe("video", () => {
  it("writes the credits into every frame and returns one file", async () => {
    const texts: string[] = [];
    const g = { drawImage: vi.fn(), fillRect: vi.fn(), fillText: (t: string) => texts.push(t), measureText: () => ({ width: 50 }) };
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(g as never);
    const track = { stop: vi.fn() };
    HTMLCanvasElement.prototype.captureStream = () => ({ getTracks: () => [track] }) as never;
    class Recorder {
      state = "recording";
      ondataavailable?: (e: { data: Blob }) => void;
      onstop?: () => void;
      start() {
        setTimeout(() => this.ondataavailable?.({ data: new Blob(["head"]) }), 20);
      }
      stop() {
        this.state = "inactive";
        this.ondataavailable?.({ data: new Blob(["abc"]) });
        this.onstop?.();
      }
    }
    vi.stubGlobal("MediaRecorder", Recorder);
    const source = document.createElement("canvas");
    source.width = 3001;
    source.height = 1501;
    const r = record(source, ["© A", "© B"], "video/mp4;codecs=avc1");
    r.frame();
    const blob = await r.stop();
    expect(blob.type).toBe("video/mp4");
    expect(blob.size).toBe(7); // waited for the beginning
    expect(texts).toEqual(["© A | © B", "© A | © B"]);
    const [, , , w, h] = g.drawImage.mock.calls[0]!;
    expect([w % 2, h % 2, w <= 1920, h <= 1080]).toEqual([0, 0, true, true]);
    expect(track.stop).toHaveBeenCalled();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });
  it("is off where terms or changing credits forbid it", () => {
    useStore.setState({ google: true });
    show(<VideoButton />, {});
    expect(screen.getByRole("button", { name: "Record video" })).toBeDisabled();
  });
});
