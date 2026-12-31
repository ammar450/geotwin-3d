"use client";

import { useQuery } from "@tanstack/react-query";
import { Bot, Boxes, ClipboardCheck, Eye, Gauge, Layers, ListTodo, Ruler, X } from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { AnalysisPanel, AssistantPanel } from "@/panels/AnalysisPanel";
import { AssetsPanel } from "@/panels/AssetsPanel";
import { InspectPanel } from "@/panels/InspectPanel";
import { JobsPanel, useJobWatcher } from "@/panels/JobsPanel";
import { LayersPanel } from "@/panels/LayersPanel";
import { GeorefDialog } from "@/panels/GeorefDialog";
import { OverviewPanel } from "@/panels/OverviewPanel";
import { present, ViewPanel } from "@/panels/ViewPanel";
import { UploadDialog } from "@/panels/UploadDialog";
import { ClipBar, DrawBar, StatusBar, Swipe, TimeBar, TopBar } from "./Bars";
import { PresentBar } from "./PresentBar";
import { Inspector } from "./Inspector";
import { Button, Empty, IconButton, Note } from "./ui";
import { api, ApiError, errorText } from "@/lib/api";
import { boundsOf, merge } from "@/lib/geo";
import { ProjectContext, useAssetMap, useDatasets, useJobs, useProject } from "@/lib/queries";
import { type Panel, restoreDisplay, useStore } from "@/lib/store";
import { can, type Project } from "@/lib/types";

const CesiumView = dynamic(() => import("@/map/CesiumView"), { ssr: false });
const MapView = dynamic(() => import("@/map/MapView"), { ssr: false });

const PANELS: [Panel, string, typeof Layers][] = [
  ["overview", "Overview", Gauge],
  ["layers", "Layers", Layers],
  ["view", "View", Eye],
  ["assets", "Assets", Boxes],
  ["inspect", "Inspect", ClipboardCheck],
  ["analysis", "Analysis", Ruler],
  ["jobs", "Jobs", ListTodo],
  ["assistant", "Ask", Bot],
];

export function Workspace({ id }: { id: string }) {
  const project = useQuery({ queryKey: ["project", id], queryFn: () => api<Project>(`/projects/${id}`) });
  useEffect(() => useStore.getState().reset, [id]);
  if (project.data)
    return (
      <ProjectContext value={project.data}>
        <Desk />
      </ProjectContext>
    );
  const status = project.error instanceof ApiError ? project.error.status : 0;
  return (
    <main className="grid h-full place-items-center p-6">
      {project.error ? (
        <div className="space-y-3 text-center">
          <Note kind="error">{status === 401 ? "Your session has ended." : status === 404 ? "This project does not exist, or you have no access to it." : errorText(project.error)}</Note>
          <Link className="text-brand underline" href={status === 401 ? "/login" : "/projects"}>
            {status === 401 ? "Sign in" : "All projects"}
          </Link>
        </div>
      ) : (
        <Empty>Loading project…</Empty>
      )}
    </main>
  );
}

function useZoomAll() {
  const datasets = useDatasets();
  const assets = useAssetMap();
  const all = merge([
    ...(datasets.data ?? []).flatMap((d) => (d.render.bounds ? [d.render.bounds] : [])),
    ...(assets.data?.features.length ? [boundsOf(assets.data.features.map((f) => f.geometry))!] : []),
  ]);
  const started = useRef(false);
  const ready = datasets.isSuccess && assets.isSuccess;
  useEffect(() => {
    if (started.current || !ready || !all) return;
    started.current = true;
    useStore.getState().flyTo(all);
  }, [ready, all]);
  return () => useStore.getState().flyTo(all);
}

function useShortcuts(zoomAll: () => void, help: () => void) {
  const latest = useRef({ zoomAll, help });
  useEffect(() => {
    latest.current = { zoomAll, help };
  });
  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest("input:not([type=range]):not([type=checkbox]), textarea, select, [role=dialog]")) return;
      const s = useStore.getState();
      const key = e.key.toLowerCase();
      if (e.ctrlKey || e.metaKey) {
        if (key === "z" && !e.shiftKey) void s.undo();
        else if (key === "y" || (key === "z" && e.shiftKey)) void s.redo();
        else return;
        return e.preventDefault();
      }
      if (e.altKey) return;
      const toggle = (kind: "distance" | "area" | "height") => (s.drawing?.kind === kind ? s.cancelDrawing() : s.draw(kind));
      const actions: Record<string, () => unknown> = {
        "1": () => s.set({ mode: "2d" }),
        "2": () => s.set({ mode: "3d" }),
        "3": () => s.set({ mode: "split" }),
        d: () => toggle("distance"),
        a: () => toggle("area"),
        h: () => toggle("height"),
        c: () => s.set({ clip: { ...s.clip, enabled: !s.clip.enabled } }),
        f: () => latest.current.zoomAll(),
        "?": () => latest.current.help(),
        escape: () => (s.presenting ? present(false) : s.drawing ? s.cancelDrawing() : s.selection ? s.select(null) : s.set({ result: null })),
        ...(s.drawing && t.tagName !== "BUTTON" ? { enter: s.finishDrawing, backspace: s.removePoint } : {}),
      };
      const run = actions[key];
      if (run) {
        run();
        e.preventDefault();
      }
    };
    window.addEventListener("keydown", down);
    return () => window.removeEventListener("keydown", down);
  }, []);
}

/** Explains an empty globe: no data yet, still importing, or waiting for a coordinate system. */
function NothingToSee({ onUpload }: { onUpload: () => void }) {
  const project = useProject();
  const datasets = useDatasets();
  const assets = useAssetMap();
  const [locate, setLocate] = useState<string | null>(null);
  const list = datasets.data ?? [];
  const lost = list.filter((d) => d.status === "needs_crs");
  const target = list.find((d) => d.id === locate);
  const seen = !datasets.isSuccess || !assets.isSuccess || list.some((d) => d.render.bounds) || assets.data.features.length > 0;
  if (target) return <GeorefDialog dataset={target} onClose={() => setLocate(null)} />;
  if (seen) return null;
  const working = list.some((d) => d.status === "pending" || d.status === "processing");
  const editor = can(project.role, "editor");
  return (
    <div role="status" className="absolute left-1/2 top-6 z-10 w-96 max-w-[90%] -translate-x-1/2 space-y-3 rounded-md border border-line bg-white p-4 text-sm shadow-lg">
      {working ? (
        <p>Your data is being imported. It appears here when it is ready.</p>
      ) : lost.length ? (
        <>
          <p>
            <b>{lost[0]!.name}</b> cannot be shown yet: the file does not say which coordinate system it uses.
          </p>
          {editor && (
            <Button variant="primary" onClick={() => setLocate(lost[0]!.id)}>
              Choose coordinate system
            </Button>
          )}
        </>
      ) : (
        <>
          <p>This project has no data to show, so you only see the globe.</p>
          <div className="flex flex-wrap items-center gap-3">
            {editor && (
              <Button variant="primary" onClick={onUpload}>
                Import data
              </Button>
            )}
            <Link className="text-brand underline" href="/projects">
              Open another project
            </Link>
          </div>
        </>
      )}
    </div>
  );
}

function Desk() {
  const { mode, panel, set, notice, presenting } = useStore();
  const [open, setOpen] = useState(true);
  const [upload, setUpload] = useState(false);
  const [help, setHelp] = useState(false);
  const zoomAll = useZoomAll();
  useShortcuts(zoomAll, () => setHelp(true));
  useJobWatcher();
  useEffect(() => restoreDisplay(), []);
  const busy = useJobs().data?.filter((j) => j.status === "queued" || j.status === "running").length ?? 0;
  return (
    <div className="flex h-full flex-col">
      {!presenting && <TopBar help={help} setHelp={setHelp} />}
      <div className="relative flex min-h-0 flex-1">
        <nav aria-label="Panels" className={presenting ? "hidden" : "flex w-16 shrink-0 flex-col border-r border-line bg-white py-1"}>
          {PANELS.map(([k, label, Icon]) => (
            <button
              key={k}
              type="button"
              aria-pressed={open && panel === k}
              onClick={() => (setOpen(!(open && panel === k)), set({ panel: k }))}
              className={`relative mx-1 my-0.5 flex flex-col items-center gap-0.5 rounded py-1.5 text-[11px] ${open && panel === k ? "bg-brand/10 font-medium text-brand-dark" : "text-soft hover:bg-sunk"}`}
            >
              <Icon size={18} aria-hidden />
              {label}
              {k === "jobs" && busy > 0 && <span className="absolute right-1.5 top-0.5 rounded-full bg-brand px-1.5 text-[10px] text-white">{busy}</span>}
            </button>
          ))}
        </nav>
        {open && !presenting && (
          <div className="w-80 shrink-0 overflow-y-auto border-r border-line bg-white max-md:absolute max-md:inset-y-0 max-md:left-16 max-md:z-20">
            {panel === "overview" && <OverviewPanel />}
            {panel === "layers" && <LayersPanel onUpload={() => setUpload(true)} />}
            {panel === "view" && <ViewPanel />}
            {panel === "assets" && <AssetsPanel />}
            {panel === "inspect" && <InspectPanel />}
            {panel === "analysis" && <AnalysisPanel />}
            {panel === "jobs" && <JobsPanel />}
            {panel === "assistant" && <AssistantPanel />}
          </div>
        )}
        <main className="relative flex min-w-0 flex-1">
          {mode !== "3d" && (
            <div className="relative flex-1 border-r border-line">
              <MapView />
            </div>
          )}
          {mode !== "2d" && (
            <div className="relative flex-1">
              <CesiumView />
              <Swipe />
              {presenting ? <PresentBar /> : <ClipBar />}
            </div>
          )}
          <DrawBar />
          <NothingToSee onUpload={() => setUpload(true)} />
          {notice && <Toast key={notice.n} {...notice} />}
        </main>
        {!presenting && <Inspector />}
      </div>
      {!presenting && <TimeBar />}
      {!presenting && <StatusBar />}
      {upload && <UploadDialog onClose={() => setUpload(false)} />}
    </div>
  );
}

function Toast({ text, kind }: { text: string; kind: "info" | "error" }) {
  const close = () => useStore.setState({ notice: null });
  useEffect(() => {
    if (kind === "error") return;
    const t = setTimeout(close, 5000);
    return () => clearTimeout(t);
  }, [kind]);
  return (
    <div role={kind === "error" ? "alert" : "status"} className={`absolute bottom-12 left-1/2 z-30 flex max-w-lg -translate-x-1/2 items-center gap-2 rounded-md px-3 py-1.5 text-sm text-white shadow-lg ${kind === "error" ? "bg-bad" : "bg-ink"}`}>
      {text}
      <IconButton label="Dismiss" className="!size-6 hover:!bg-white/20" onClick={close}>
        <X size={14} />
      </IconButton>
    </div>
  );
}
