"use client";

import { Crosshair, Eye, EyeOff, MapPin, Plus, Settings2, Trash2 } from "lucide-react";
import { useState } from "react";
import { Button, Check, Dialog, Dot, Empty, Field, IconButton, Input, Note, Rows, Section, Select, useAction } from "@/components/ui";
import { api, errorText } from "@/lib/api";
import { bytes, day, moment, number, title } from "@/lib/format";
import { classColor, className, sortSurveys } from "@/lib/geo";
import { useDatasets, useLayers, useP, useProject, useRefresh, useSurveys } from "@/lib/queries";
import { useStore } from "@/lib/store";
import { can, type Bounds, type Dataset, type Layer, type LayerStyle } from "@/lib/types";
import { GeorefDialog } from "./GeorefDialog";

const STATUS: Record<Dataset["status"], string> = {
  pending: "Waiting",
  processing: "Processing",
  ready: "Ready",
  needs_crs: "Needs a location",
  failed: "Failed",
  cancelled: "Cancelled",
};

export function LayersPanel({ onUpload }: { onUpload: () => void }) {
  const project = useProject();
  const datasets = useDatasets();
  const layers = useLayers().data ?? [];
  const editor = can(project.role, "editor");
  const [survey, setSurvey] = useState(false);
  const surveys = sortSurveys(useSurveys().data ?? []);
  const list = datasets.data ?? [];
  const ordered = [...layers.flatMap((l) => list.find((d) => d.id === l.dataset_id) ?? []), ...list.filter((d) => !layers.some((l) => l.dataset_id === d.id))];
  const { terrain, set } = useStore();
  const dems = list.filter((d) => d.status === "ready" && d.meta.role === "dem");

  return (
    <>
      <Section
        title="Datasets"
        action={
          editor && (
            <Button variant="primary" onClick={onUpload}>
              <Plus size={14} /> Import
            </Button>
          )
        }
      >
        {datasets.isError && <Note kind="error">{errorText(datasets.error)}</Note>}
        {datasets.isPending && <Empty>Loading…</Empty>}
        {datasets.isSuccess && !list.length && <Empty>No data yet. Import a point cloud, model, map or elevation file to begin.</Empty>}
        <ul className="-mx-3 divide-y divide-line">
          {ordered.map((d) => (
            <DatasetRow key={d.id} dataset={d} layer={layers.find((l) => l.dataset_id === d.id)} editor={editor} />
          ))}
        </ul>
      </Section>
      <Section title="Ground in 3D">
        <Select aria-label="Ground in 3D" value={terrain} onChange={(e) => set({ terrain: e.target.value })}>
          <option value="auto">Automatic: visible terrain, otherwise flat</option>
          <option value="level">Flat, at the lowest data height</option>
          <option value="ellipsoid">Flat, at height zero</option>
          {dems.map((d) => (
            <option key={d.id} value={d.id}>
              Terrain from {d.name}
            </option>
          ))}
        </Select>
      </Section>
      <Section title="Surveys" action={editor && <Button onClick={() => setSurvey(true)}>Add</Button>}>
        {surveys.length ? (
          <ul className="space-y-1 text-sm">
            {surveys.map((s) => (
              <li key={s.id} className="flex justify-between gap-2">
                <span className="truncate">{s.name}</span>
                <span className="shrink-0 text-soft">
                  {day(s.captured_on)}
                  {s.accuracy_m !== null && `, ±${number(s.accuracy_m)} m`}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-soft">Surveys give datasets a date, so they can be compared.</p>
        )}
      </Section>
      {survey && <SurveyDialog onClose={() => setSurvey(false)} />}
    </>
  );
}

function SurveyDialog({ onClose }: { onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const { busy, note, run } = useAction();
  const [f, setF] = useState({ name: "", captured_on: "", method: "", accuracy_m: "" });
  return (
    <Dialog title="Add survey" open onClose={onClose}>
      <form
        className="space-y-3"
        onSubmit={async (e) => {
          e.preventDefault();
          if (await run(() => api(`/projects/${project.id}/surveys`, { json: { ...f, accuracy_m: f.accuracy_m ? Number(f.accuracy_m) : null } }))) {
            await refresh("surveys");
            onClose();
          }
        }}
      >
        <Field label="Name">
          <Input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
        </Field>
        <Field label="Date of capture">
          <Input required type="date" value={f.captured_on} onChange={(e) => setF({ ...f, captured_on: e.target.value })} />
        </Field>
        <Field label="Method">
          <Input value={f.method} placeholder="e.g. airborne laser scanning" onChange={(e) => setF({ ...f, method: e.target.value })} />
        </Field>
        <Field label="Accuracy, one standard deviation (m)" hint="From the survey report. Used for uncertainty and change thresholds.">
          <Input type="number" step="any" min="0" value={f.accuracy_m} onChange={(e) => setF({ ...f, accuracy_m: e.target.value })} />
        </Field>
        {note}
        <div className="flex justify-end">
          <Button variant="primary" type="submit" disabled={busy}>
            Add survey
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function DatasetRow({ dataset: d, layer, editor }: { dataset: Dataset; layer?: Layer; editor: boolean }) {
  const project = useProject();
  const refresh = useRefresh();
  const [open, setOpen] = useState(false);
  const [georef, setGeoref] = useState(false);
  const selected = useStore((s) => s.selection?.type === "dataset" && s.selection.id === d.id);
  const { note, run } = useAction();
  const { flyTo, select } = useStore();
  const bounds: Bounds | null | undefined = d.render.bounds;
  const photo = useDatasets().data?.find((x) => x.status === "ready" && x.kind === "raster" && x.meta.role === "image");

  const change = (patch: Partial<Layer>, undoable = true) =>
    run(async () => {
      if (!layer) return;
      const send = async (p: Partial<Layer>) => {
        await api(`/projects/${project.id}/layers/${layer.id}`, { method: "PATCH", json: p });
        await refresh("layers");
      };
      const old = Object.fromEntries(Object.keys(patch).map((k) => [k, layer[k as keyof Layer]])) as Partial<Layer>;
      await send(patch);
      if (undoable) useStore.getState().did({ label: `change of layer ${d.name}`, undo: () => send(old), redo: () => send(patch) });
    });
  const style = (s: LayerStyle) => change({ style: { ...layer?.style, ...s } });

  return (
    <li className={selected ? "bg-brand/5" : ""}>
      <div className="flex items-center gap-1 px-2 py-1">
        <IconButton label={layer?.visible ? `Hide ${d.name}` : `Show ${d.name}`} disabled={!layer || !editor} onClick={() => void change({ visible: !layer!.visible })}>
          {layer?.visible ? <Eye size={16} /> : <EyeOff size={16} className="text-soft" />}
        </IconButton>
        <button type="button" className="min-w-0 flex-1 py-1 text-left" onClick={() => select({ type: "dataset", id: d.id })}>
          <span className="block truncate text-sm font-medium">{d.name}</span>
          <span className={`block text-xs ${d.status === "failed" ? "text-bad" : d.status === "needs_crs" ? "text-warn" : "text-soft"}`}>
            {d.status === "ready" ? `${d.format.toUpperCase()}${d.meta.points ? `, ${d.meta.points.toLocaleString("en-GB")} points` : ""}${d.meta.splats ? `, ${d.meta.splats.toLocaleString("en-GB")} splats` : ""}` : STATUS[d.status]}
            {d.synthetic && ", synthetic"}
          </span>
        </button>
        {d.status === "needs_crs" && editor && (
          <Button onClick={() => setGeoref(true)}>
            <MapPin size={14} /> Locate
          </Button>
        )}
        <IconButton label={`Zoom to ${d.name}`} disabled={!bounds} onClick={() => flyTo(bounds)}>
          <Crosshair size={16} />
        </IconButton>
        <IconButton label={`Settings of ${d.name}`} aria-expanded={open} active={open} onClick={() => setOpen(!open)}>
          <Settings2 size={16} />
        </IconButton>
      </div>
      {open && (
        <div className="space-y-3 border-t border-line bg-sunk px-3 py-3">
          {d.error && <Note kind="error">{d.error}</Note>}
          {note}
          {layer && d.status === "ready" && (
            <>
              {d.kind !== "splat" && <Field label={`Opacity: ${Math.round(layer.opacity * 100)} %`}>
                <input type="range" className="w-full accent-brand" min={0.1} max={1} step={0.05} defaultValue={layer.opacity} disabled={!editor} onPointerUp={(e) => void change({ opacity: Number(e.currentTarget.value) })} onKeyUp={(e) => void change({ opacity: Number(e.currentTarget.value) })} />
              </Field>}
              {d.kind === "pointcloud" && <CloudStyle dataset={d} layer={layer} disabled={!editor} onChange={style} />}
              {d.kind === "mesh" && !d.meta.textured && <p className="text-xs text-soft">Model without photo textures.</p>}
              {d.kind === "mesh" && !d.meta.textured && photo && (
                <Check label={`Lay ${photo.name} over the roofs`} checked={!!layer.style.drape} disabled={!editor} onChange={(e) => void style({ drape: e.target.checked })} />
              )}
              {d.kind === "mesh" && !d.meta.textured && layer.style.drape && <p className="text-xs text-soft">The photo was taken from above, so walls only repeat the colour of the roof edge.</p>}
              {d.kind === "mesh" && d.meta.pickable_components !== false && <Check label="Colour by condition of the assets" checked={!!layer.style.by_condition} disabled={!editor} onChange={(e) => void style({ by_condition: e.target.checked })} />}
              {!!layer.style.hidden_parts?.length && (
                <Button disabled={!editor} onClick={() => void style({ hidden_parts: [] })}>
                  Show {layer.style.hidden_parts.length} hidden parts
                </Button>
              )}
              {d.kind === "raster" && d.meta.role === "dem" && <Check label="Surface model: includes roofs and trees" checked={!!layer.style.surface_model} disabled={!editor} onChange={(e) => void style({ surface_model: e.target.checked })} />}
              {d.kind === "raster" && d.meta.role === "dem" && <Check label="Shaded relief" checked={!!layer.style.hillshade} disabled={!editor} onChange={(e) => void style({ hillshade: e.target.checked })} />}
            </>
          )}
          <div className="flex flex-wrap gap-2">
            {editor && d.kind !== "tiles3d" && ["ready", "needs_crs", "failed", "cancelled"].includes(d.status) && <Button onClick={() => setGeoref(true)}>Georeference</Button>}
            <Button onClick={() => window.open(`/api/projects/${project.id}/datasets/${d.id}/download`)}>Download original</Button>
            {editor && (
              <ConfirmButton
                label="Delete"
                question="Delete the dataset and its files?"
                onConfirm={() =>
                  run(async () => {
                    await api(`/projects/${project.id}/datasets/${d.id}`, { method: "DELETE" });
                    select(null);
                    await refresh("datasets", "layers", "surveys", "assets.geojson");
                  }, "Dataset deleted")
                }
              />
            )}
          </div>
        </div>
      )}
      {georef && <GeorefDialog dataset={d} onClose={() => setGeoref(false)} />}
    </li>
  );
}

export function ConfirmButton({ label, question, onConfirm }: { label: string; question: string; onConfirm: () => unknown }) {
  const [ask, setAsk] = useState(false);
  if (!ask)
    return (
      <Button variant="danger" onClick={() => setAsk(true)}>
        <Trash2 size={14} /> {label}
      </Button>
    );
  return (
    <span role="group" aria-label={question} className="inline-flex items-center gap-2 text-sm">
      {question}
      <Button variant="danger" onClick={() => (setAsk(false), onConfirm())}>
        {label}
      </Button>
      <Button onClick={() => setAsk(false)}>Keep</Button>
    </span>
  );
}

function CloudStyle({ dataset: d, layer, disabled, onChange }: { dataset: Dataset; layer: Layer; disabled: boolean; onChange: (s: LayerStyle) => unknown }) {
  const classes = Object.entries(d.meta.classes ?? {}).map(([c, n]) => [Number(c), n] as const);
  const properties = d.render.properties ?? [];
  const hidden = layer.style.hidden_classes ?? [];
  const by = layer.style.color_by ?? (d.meta.has_rgb ? "rgb" : "Elevation");
  const has = (p: string) => !properties.length || properties.includes(p);
  return (
    <>
      <div className="grid grid-cols-2 gap-2">
        <Field label="Colour by">
          <Select value={by} disabled={disabled} onChange={(e) => onChange({ color_by: e.target.value as LayerStyle["color_by"] })}>
            <option value="rgb" disabled={!d.meta.has_rgb}>
              Recorded colour
            </option>
            <option value="Elevation">Height</option>
            <option value="Intensity" disabled={!has("Intensity")}>
              Intensity
            </option>
            <option value="Classification" disabled={!classes.length}>
              Class
            </option>
            <option value="plain">Single colour</option>
          </Select>
        </Field>
        <Field label="Point size">
          <Select value={layer.style.point_size ?? 3} disabled={disabled} onChange={(e) => onChange({ point_size: Number(e.target.value) })}>
            {[1, 2, 3, 4, 6, 8].map((n) => (
              <option key={n} value={n}>
                {n} px
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {classes.length > 0 && (
        <fieldset>
          <legend className="mb-1 text-xs font-medium text-soft">Classes shown</legend>
          {classes.map(([c, n]) => (
            <Check
              key={c}
              checked={!hidden.includes(c)}
              disabled={disabled}
              onChange={(e) => onChange({ hidden_classes: e.target.checked ? hidden.filter((h) => h !== c) : [...hidden, c] })}
              label={
                <span className="flex flex-1 items-center gap-2">
                  <Dot color={classColor(c)} /> {className(c)} <span className="text-xs text-soft">{n.toLocaleString("en-GB")}</span>
                </span>
              }
            />
          ))}
        </fieldset>
      )}
    </>
  );
}

/** Everything known about a dataset, including how it came to be. */
export function DatasetDetails({ id }: { id: string }) {
  const project = useProject();
  const refresh = useRefresh();
  const { data: d, error } = useP<Dataset>(`datasets/${id}`);
  const surveys = useSurveys().data ?? [];
  const { note, run } = useAction();
  if (error) return <Note kind="error">{errorText(error)}</Note>;
  if (!d) return <Empty>Loading…</Empty>;
  const editor = can(project.role, "editor");
  return (
    <>
      <Section title={d.name}>
        <Rows
          rows={[
            ["Status", STATUS[d.status]],
            ["Format", `${d.format.toUpperCase()} (${title(d.kind)})`],
            ["File", `${d.filename ?? ""}, ${bytes(d.size_bytes)}`],
            ...(d.meta.points ? ([["Points", d.meta.points.toLocaleString("en-GB")]] as [string, string][]) : []),
            ...(typeof d.meta.components === "number" ? ([["Components", String(d.meta.components)]] as [string, string][]) : []),
            ["Coordinate system", d.crs ? `${d.crs.name}${d.crs.epsg ? ` (EPSG:${d.crs.epsg})` : ""}` : "Unknown"],
            ["Set by", d.crs_origin === "file" ? "The file itself" : d.crs_origin === "user" ? "A user" : "–"],
            ["Vertical datum", d.vertical_datum],
            ["Height correction", `${number(d.vertical_offset_m)} m`],
            ["Transformed", d.transform ? "Yes" : "No"],
            ...(d.render.placement_error_m !== undefined ? ([["Placement error", `${number(d.render.placement_error_m)} m`]] as [string, string][]) : []),
            ["License", d.license || "Not recorded"],
            ["Attribution", d.attribution || "Not recorded"],
          ]}
        />
        {d.synthetic && <Note kind="warn">Synthetic data. It does not describe a real place.</Note>}
        {(d.error || !!d.meta.warnings?.length) && (
          <div className="mt-2">
            <Note kind={d.error ? "error" : "warn"}>{d.error ?? d.meta.warnings!.join(" ")}</Note>
          </div>
        )}
      </Section>
      <Section title="Survey">
        <Select
          aria-label="Survey"
          disabled={!editor}
          value={d.survey_id ?? ""}
          onChange={(e) =>
            void run(async () => {
              await api(`/projects/${project.id}/datasets/${id}`, { method: "PATCH", json: { survey_id: e.target.value || null } });
              await refresh("datasets");
            })
          }
        >
          <option value="">None</option>
          {surveys.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name} ({s.captured_on})
            </option>
          ))}
        </Select>
        {note}
      </Section>
      {d.capabilities.includes("components") && editor && <RegisterComponents dataset={d} />}
      <Section title="History">
        <ol className="space-y-1.5 text-sm">
          {(d.provenance ?? []).map((p, i) => (
            <li key={i}>
              <span className="font-medium">{title(String(p.step ?? p.action ?? "step"))}</span>
              {typeof p.at === "string" && <span className="text-soft"> {moment(p.at)}</span>}
            </li>
          ))}
        </ol>
        {d.sha256 && <p className="mt-2 break-all text-xs text-soft">SHA-256 {d.sha256}</p>}
        {(d.versions?.length ?? 0) > 1 && (
          <ul className="mt-2 space-y-1 text-sm">
            {d.versions!.map((v) => (
              <li key={v.number} className="flex items-center justify-between gap-2">
                <span className="truncate">
                  Version {v.number}, {v.filename}
                </span>
                {v.number === d.version ? (
                  <span className="text-soft">In use</span>
                ) : (
                  editor && (
                    <Button
                      onClick={() =>
                        void run(async () => {
                          await api(`/projects/${project.id}/datasets/${id}/versions/${v.number}/activate`, { method: "POST" });
                          await refresh("datasets", "layers", "jobs");
                        })
                      }
                    >
                      Use
                    </Button>
                  )
                )}
              </li>
            ))}
          </ul>
        )}
      </Section>
    </>
  );
}

function RegisterComponents({ dataset }: { dataset: Dataset }) {
  const project = useProject();
  const refresh = useRefresh();
  const { busy, note, run } = useAction();
  const [prefix, setPrefix] = useState("");
  return (
    <Section title="Register components as assets">
      <div className="flex items-end gap-2">
        <Field label="Code prefix">
          <Input value={prefix} maxLength={30} onChange={(e) => setPrefix(e.target.value)} />
        </Field>
        <Button
          disabled={busy}
          onClick={() =>
            void run(async () => {
              const r = await api<{ created: number }>(`/projects/${project.id}/datasets/${dataset.id}/register-assets`, { json: { code_prefix: prefix } });
              await refresh("assets", "assets.geojson");
              useStore.getState().notify(`${r.created} assets registered`);
            })
          }
        >
          Register all {String(dataset.meta.components ?? dataset.meta.features ?? "")}
        </Button>
      </div>
      {note}
    </Section>
  );
}
