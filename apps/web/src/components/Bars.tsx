"use client";

import { useQuery } from "@tanstack/react-query";
import { Bookmark, Box, Columns2, Keyboard, Link2, Map as MapIcon, Redo2, Ruler, Scissors, Settings, Spline, SquareDashed, Undo2, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Button, Check, Dialog, Field, IconButton, Input, Note, Rows, Select, useAction } from "@/components/ui";
import { api, errorText } from "@/lib/api";
import type { View } from "@/lib/camera";
import { coordinate, day, number, quantity } from "@/lib/format";
import { sortSurveys } from "@/lib/geo";
import { useDatasets, useP, useProject, useRefresh, useSurveys } from "@/lib/queries";
import { type DrawKind, type Mode, useStore } from "@/lib/store";
import { can } from "@/lib/types";
import { SettingsDialog } from "@/panels/SettingsDialog";

export const SHORTCUTS: [string, string][] = [
  ["1 / 2 / 3", "Map, 3D, both"],
  ["D / A / H", "Measure distance, area, height"],
  ["Enter", "Finish drawing"],
  ["Backspace", "Remove the last point"],
  ["Esc", "Cancel, or close details"],
  ["F", "Zoom to all data"],
  ["C", "Clipping"],
  ["Ctrl+Z / Ctrl+Y", "Undo, redo"],
  ["?", "This list"],
];

export function TopBar({ help, setHelp }: { help: boolean; setHelp: (v: boolean) => void }) {
  const project = useProject();
  const { mode, set, drawing, draw, cancelDrawing, past, future, undo, redo, clip, synced } = useStore();
  const [dialog, setDialog] = useState<"settings" | "bookmarks" | null>(null);
  const measure = (kind: DrawKind, label: string, icon: React.ReactNode) => (
    <IconButton label={label} active={drawing?.kind === kind && !drawing.done} onClick={() => (drawing?.kind === kind ? cancelDrawing() : draw(kind))}>
      {icon}
    </IconButton>
  );
  const modes: [Mode, string, React.ReactNode][] = [
    ["2d", "Map", <MapIcon key="m" size={16} />],
    ["3d", "3D view", <Box key="b" size={16} />],
    ["split", "Map and 3D side by side", <Columns2 key="c" size={16} />],
  ];
  const line = <span aria-hidden className="mx-1 h-5 w-px bg-line" />;
  return (
    <header className="flex h-11 shrink-0 items-center gap-0.5 border-b border-line bg-white px-2">
      <Link href="/projects" className="rounded px-2 py-1 text-sm text-soft hover:bg-sunk">
        Projects
      </Link>
      <span aria-hidden className="text-soft">
        /
      </span>
      <h1 className="mr-2 min-w-0 truncate px-1 text-sm font-semibold">{project.name}</h1>
      <div role="group" aria-label="View" className="flex">
        {modes.map(([m, l, icon]) => (
          <IconButton key={m} label={l} active={mode === m} onClick={() => set({ mode: m })}>
            {icon}
          </IconButton>
        ))}
      </div>
      {mode === "split" && (
        <IconButton label="Move both views together" active={synced} onClick={() => set({ synced: !synced })}>
          <Link2 size={16} />
        </IconButton>
      )}
      {line}
      <div role="group" aria-label="Measure" className="flex">
        {measure("distance", "Measure distance", <Spline size={16} />)}
        {measure("area", "Measure area", <SquareDashed size={16} />)}
        {measure("height", "Measure height difference", <Ruler size={16} />)}
      </div>
      <IconButton label="Clip the 3D view" active={clip.enabled} disabled={mode === "2d"} onClick={() => set({ clip: { ...clip, enabled: !clip.enabled } })}>
        <Scissors size={16} />
      </IconButton>
      {line}
      <IconButton label={past.length ? `Undo ${past.at(-1)!.label}` : "Undo"} disabled={!past.length} onClick={() => void undo()}>
        <Undo2 size={16} />
      </IconButton>
      <IconButton label={future.length ? `Redo ${future.at(-1)!.label}` : "Redo"} disabled={!future.length} onClick={() => void redo()}>
        <Redo2 size={16} />
      </IconButton>
      <span className="flex-1" />
      <IconButton label="Saved views" onClick={() => setDialog("bookmarks")}>
        <Bookmark size={16} />
      </IconButton>
      <IconButton label="Keyboard shortcuts" onClick={() => setHelp(true)}>
        <Keyboard size={16} />
      </IconButton>
      <IconButton label="Project settings" onClick={() => setDialog("settings")}>
        <Settings size={16} />
      </IconButton>
      {dialog === "settings" && <SettingsDialog onClose={() => setDialog(null)} />}
      {dialog === "bookmarks" && <Bookmarks onClose={() => setDialog(null)} />}
      <Dialog title="Keyboard shortcuts" open={help} onClose={() => setHelp(false)}>
        <Rows rows={SHORTCUTS.map(([k, v]) => [k, v])} />
      </Dialog>
    </header>
  );
}

function Bookmarks({ onClose }: { onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const list = useP<{ id: string; name: string; camera: View }[]>("bookmarks").data ?? [];
  const { view, set } = useStore();
  const [name, setName] = useState("");
  const { busy, note, run } = useAction();
  const edit = can(project.role, "inspector");
  const url = `/projects/${project.id}/bookmarks`;
  return (
    <Dialog title="Saved views" open onClose={onClose}>
      <ul className="mb-3 divide-y divide-line">
        {list.map((b) => (
          <li key={b.id} className="flex items-center justify-between py-1">
            <button type="button" className="flex-1 py-1 text-left text-sm font-medium hover:underline" onClick={() => (set({ view: { ...b.camera, source: "bookmark" } }), onClose())}>
              {b.name}
            </button>
            {edit && (
              <IconButton
                label={`Delete ${b.name}`}
                onClick={() =>
                  void run(async () => {
                    await api(`${url}/${b.id}`, { method: "DELETE" });
                    await refresh("bookmarks");
                  })
                }
              >
                <X size={14} />
              </IconButton>
            )}
          </li>
        ))}
        {!list.length && <li className="text-sm text-soft">No saved views yet.</li>}
      </ul>
      {edit && view && (
        <form
          className="flex items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              const { lon, lat, range, heading, tilt } = view;
              await api(url, { json: { name, camera: { lon, lat, range, heading, tilt } } });
              setName("");
              await refresh("bookmarks");
            });
          }}
        >
          <div className="flex-1">
            <Field label="Save the current view as">
              <Input required value={name} onChange={(e) => setName(e.target.value)} />
            </Field>
          </div>
          <Button type="submit" variant="primary" disabled={busy}>
            Save
          </Button>
        </form>
      )}
      {note}
    </Dialog>
  );
}

/** Instructions while drawing, then the measurement the server calculated. */
export function DrawBar() {
  const project = useProject();
  const refresh = useRefresh();
  const { drawing: d, finishDrawing, cancelDrawing, removePoint, mode, selection } = useStore();
  const [name, setName] = useState("");
  const { busy, note, run } = useAction();
  const body = d && { kind: d.kind, coordinates: d.points };
  const measured = useQuery({
    queryKey: ["measure", project.id, body],
    queryFn: () => api<Record<string, unknown>>(`/projects/${project.id}/measure`, { json: body }),
    enabled: !!d?.finished && !d.done,
    retry: false,
  });
  if (!d) return null;
  const hint = d.kind === "point" ? "Click the position." : d.kind === "height" ? "Click the lower, then the upper point." : "Click to add points. Double-click or press Enter to finish.";
  const flat = mode === "2d" || d.points.some((p) => p[2] === 0);
  return (
    <div className="absolute left-1/2 top-3 z-10 w-[26rem] max-w-[calc(100%-1.5rem)] -translate-x-1/2 rounded-md border border-line bg-white p-3 shadow-md" role="status">
      {!d.finished && (
        <div className="flex items-center gap-2 text-sm">
          <span className="flex-1">
            {hint} {d.points.length > 0 && `${d.points.length} set.`}
          </span>
          {d.points.length > 0 && <Button onClick={removePoint}>Back</Button>}
          {!["point", "height"].includes(d.kind) && (
            <Button variant="primary" onClick={finishDrawing}>
              Finish
            </Button>
          )}
          <Button onClick={cancelDrawing}>Cancel</Button>
        </div>
      )}
      {d.finished && (
        <div className="space-y-2">
          {measured.isPending && <p className="text-sm">Calculating…</p>}
          {measured.error && <Note kind="error">{errorText(measured.error)}</Note>}
          {measured.data && (
            <>
              <Rows
                rows={Object.entries(measured.data)
                  .filter(([, v]) => typeof v === "number")
                  .map(([k, v]) => {
                    const q = quantity(k, v);
                    return [q.label, q.text];
                  })}
              />
              {flat && <p className="text-xs text-soft">Points set on the 2D map have no height. Measure in 3D for slope and height.</p>}
              <p className="text-xs text-soft">{typeof measured.data.crs === "string" ? `Calculated in ${measured.data.crs}. ` : ""}Accuracy is limited by the data you clicked on.</p>
            </>
          )}
          {note}
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              void run(async () => {
                await api(`/projects/${project.id}/measurements`, { json: { ...body, name, asset_id: selection?.type === "asset" ? selection.id : null } });
                await refresh("measurements");
                setName("");
                cancelDrawing();
              }, "Measurement saved");
            }}
          >
            {can(project.role, "inspector") && measured.data && (
              <>
                <Input required aria-label="Name of the measurement" placeholder="Name to save it" value={name} onChange={(e) => setName(e.target.value)} />
                <Button type="submit" variant="primary" disabled={busy}>
                  Save
                </Button>
              </>
            )}
            <Button onClick={cancelDrawing}>Close</Button>
          </form>
        </div>
      )}
    </div>
  );
}

export function ClipBar() {
  const { clip, set, mode } = useStore();
  const datasets = useDatasets().data ?? [];
  if (!clip.enabled || mode === "2d") return null;
  const b = datasets.flatMap((d) => (d.render.bounds ? [d.render.bounds] : []));
  const lo = Math.min(...b.map((x) => x[2]));
  const hi = Math.max(...b.map((x) => x[5]));
  const put = (p: Partial<typeof clip>) => set({ clip: { ...clip, ...p } });
  if (!b.length) return null;
  return (
    <div className="absolute bottom-3 right-3 z-10 w-64 space-y-2 rounded-md border border-line bg-white p-3 shadow-md" role="group" aria-label="Clipping">
      <Check label={`Cut above ${number(clip.top ?? hi, 1)} m`} checked={clip.top !== null} onChange={(e) => put({ top: e.target.checked ? (lo + hi) / 2 : null })} />
      {clip.top !== null && <input aria-label="Height of the cut" type="range" className="w-full accent-brand" min={lo} max={hi} step={(hi - lo) / 200 || 0.1} value={clip.top} onChange={(e) => put({ top: Number(e.target.value) })} />}
      <Check label="Vertical cut" checked={clip.azimuth !== null} onChange={(e) => put({ azimuth: e.target.checked ? 90 : null })} />
      {clip.azimuth !== null && (
        <>
          <Field label={`Direction: ${clip.azimuth}°`}>
            <input type="range" className="w-full accent-brand" min={0} max={359} value={clip.azimuth} onChange={(e) => put({ azimuth: Number(e.target.value) })} />
          </Field>
          <Field label={`Distance from the centre: ${clip.offset} m`}>
            <input type="range" className="w-full accent-brand" min={-500} max={500} value={clip.offset} onChange={(e) => put({ offset: Number(e.target.value) })} />
          </Field>
        </>
      )}
      <p className="text-xs text-soft">Changes the display only. Use “Cross-section” in Analysis to measure.</p>
    </div>
  );
}

/** Survey timeline with a before/after slider. */
export function TimeBar() {
  const surveys = sortSurveys(useSurveys().data ?? []);
  const datasets = useDatasets().data ?? [];
  const { survey, compare, set, mode } = useStore();
  const clouds = datasets.filter((d) => d.status === "ready" && d.render.tileset && d.survey_id);
  const date = (id: string | null) => surveys.find((s) => s.id === id)?.captured_on ?? "";
  const sorted = clouds.toSorted((a, b) => date(a.survey_id).localeCompare(date(b.survey_id)));
  if (!surveys.length) return null;
  return (
    <div className="flex h-10 shrink-0 items-center gap-2 overflow-x-auto border-t border-line bg-white px-3 text-sm" role="group" aria-label="Timeline">
      <span className="shrink-0 text-soft">Survey</span>
      <Button variant={survey ? "quiet" : "primary"} className="!py-1" aria-pressed={!survey} onClick={() => set({ survey: null })}>
        All
      </Button>
      {surveys.map((s) => (
        <Button key={s.id} variant={survey === s.id ? "primary" : "quiet"} className="shrink-0 !py-1" aria-pressed={survey === s.id} title={s.name} onClick={() => set({ survey: s.id, compare: null })}>
          {day(s.captured_on)}
        </Button>
      ))}
      <span className="flex-1" />
      {sorted.length > 1 && !compare && (
        <Button className="shrink-0 !py-1" disabled={mode === "2d"} onClick={() => set({ survey: null, compare: { before: sorted.at(-2)!.id, after: sorted.at(-1)!.id, position: 0.5 } })}>
          Before and after
        </Button>
      )}
      {compare && (
        <>
          {(["before", "after"] as const).map((side) => (
            <Select key={side} aria-label={side === "before" ? "Left side" : "Right side"} className="!w-44" value={compare[side]} onChange={(e) => set({ compare: { ...compare, [side]: e.target.value } })}>
              {sorted.map((d) => (
                <option key={d.id} value={d.id}>
                  {date(d.survey_id)} {d.name}
                </option>
              ))}
            </Select>
          ))}
          <IconButton label="End comparison" onClick={() => set({ compare: null })}>
            <X size={16} />
          </IconButton>
        </>
      )}
    </div>
  );
}

export function Swipe() {
  const { compare, set } = useStore();
  if (!compare) return null;
  return (
    <>
      <div aria-hidden className="pointer-events-none absolute inset-y-0 z-10 w-0.5 bg-white shadow" style={{ left: `${compare.position * 100}%` }} />
      <input
        type="range"
        aria-label="Divider between before and after"
        min={0}
        max={1}
        step={0.005}
        value={compare.position}
        onChange={(e) => set({ compare: { ...compare, position: Number(e.target.value) } })}
        className="absolute bottom-8 left-0 z-10 w-full accent-brand"
      />
    </>
  );
}

export function StatusBar() {
  const project = useProject();
  const { cursor, basemap, set } = useStore();
  return (
    <footer className="flex h-7 shrink-0 items-center gap-4 border-t border-line bg-white px-3 text-xs text-soft">
      <span className="min-w-72 tabular-nums" data-testid="coordinates">
        {cursor ? `${coordinate(cursor[0], cursor[1])}${Number.isFinite(cursor[2]) ? `, ${number(cursor[2], 2)} m` : ""}` : "Move over the map for coordinates"}
      </span>
      <span className="truncate">
        Measured in {project.metric_crs ? `${project.metric_crs.name} (EPSG:${project.metric_epsg})` : "– no engineering system chosen"}, heights: {project.vertical_datum}
      </span>
      <span className="flex-1" />
      <label className="flex shrink-0 items-center gap-1.5">
        Base map
        <select className="rounded border border-line bg-white" value={basemap} onChange={(e) => {
            set({ basemap: e.target.value as typeof basemap });
            localStorage.setItem("geotwin.basemap", e.target.value);
          }}>
          <option value="natural">Natural Earth (offline)</option>
          <option value="osm">OpenStreetMap (online)</option>
          <option value="none">None</option>
        </select>
      </label>
    </footer>
  );
}
