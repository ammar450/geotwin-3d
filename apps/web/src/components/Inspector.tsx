"use client";

import { Crosshair, Pencil, Plus, X } from "lucide-react";
import { useEffect, useState } from "react";
import { AssetDialog } from "@/panels/AssetsPanel";
import { ResultView } from "@/panels/AnalysisPanel";
import { Attachments, DefectRow, InspectionRow, NewInspection, TaskDialog, TaskRow } from "@/panels/InspectPanel";
import { ConfirmButton, DatasetDetails } from "@/panels/LayersPanel";
import { Button, ConditionLabel, Empty, Field, IconButton, Input, Note, Rows, Section, Select, useAction } from "@/components/ui";
import { api, errorText } from "@/lib/api";
import { day, moment, title } from "@/lib/format";
import { boundsOf } from "@/lib/geo";
import { useAsset, useAssetMap, useDatasets, useDefects, useInspections, useLayers, useP, useProject, useRefresh, useTasks, useTypes } from "@/lib/queries";
import { type Selection, useStore } from "@/lib/store";
import { type Asset, can } from "@/lib/types";

export function Inspector() {
  const { selection, result, set, select } = useStore();
  const defects = useDefects().data;
  if (!selection && !result) return null;
  const defect = selection?.type === "defect" ? defects?.find((d) => d.id === selection.id) : undefined;
  return (
    <aside aria-label="Details" className="flex w-[340px] shrink-0 flex-col overflow-hidden border-l border-line bg-white max-lg:absolute max-lg:inset-y-0 max-lg:right-0 max-lg:z-20 max-lg:shadow-lg">
      <div className="flex items-center justify-between border-b border-line px-3 py-1.5">
        <h2 className="text-sm font-semibold">{selection ? title(selection.type) : "Result"}</h2>
        <div className="flex">
          {selection && result && (
            <Button variant="quiet" onClick={() => select(null)}>
              Back to result
            </Button>
          )}
          <IconButton label="Close details" onClick={() => (selection ? select(null) : set({ result: null }))}>
            <X size={16} />
          </IconButton>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {selection?.type === "asset" && <AssetDetails key={selection.id} id={selection.id} />}
        {selection?.type === "dataset" && <DatasetDetails key={selection.id} id={selection.id} />}
        {(selection?.type === "component" || selection?.type === "feature") && <PartDetails key={selection.id} selection={selection} />}
        {defect && <DefectRow item={defect} />}
        {!selection && result && <ResultView result={result} />}
      </div>
    </aside>
  );
}

function AssetDetails({ id }: { id: string }) {
  const project = useProject();
  const refresh = useRefresh();
  const { data: a, error } = useAsset(id);
  const types = useTypes().data ?? [];
  const inspections = useInspections(id).data ?? [];
  const defects = useDefects(id).data ?? [];
  const tasks = useTasks(id).data ?? [];
  const history = useP<{ id: string; action: string; entity_type: string; user: string | null; at: string; detail: { changes?: Record<string, unknown> } }[]>(`assets/${id}/history`).data ?? [];
  const [dialog, setDialog] = useState<"edit" | "inspection" | "task" | null>(null);
  const { flyTo, select } = useStore();
  const { note, run } = useAction();
  if (error) return <Note kind="error">{errorText(error)}</Note>;
  if (!a) return <Empty>Loading…</Empty>;
  const type = types.find((t) => t.id === a.type_id);
  const editor = can(project.role, "editor");
  const label = (k: string) => type?.fields.find((f) => f.key === k);
  return (
    <>
      <Section title={`${a.code} ${a.name}`}>
        <div className="mb-3 flex flex-wrap gap-2">
          <Button disabled={!a.geometry} onClick={() => a.geometry && flyTo(boundsOf([a.geometry]))}>
            <Crosshair size={14} /> Zoom
          </Button>
          {editor && (
            <Button onClick={() => setDialog("edit")}>
              <Pencil size={14} /> Edit
            </Button>
          )}
          {can(project.role, "inspector") && (
            <Button variant="primary" onClick={() => setDialog("inspection")}>
              <Plus size={14} /> New inspection
            </Button>
          )}
        </div>
        <Rows
          rows={[
            ["Type", type?.name ?? "No type"],
            ["Condition", <ConditionLabel key="c" value={a.condition} />],
            ["Criticality", title(a.criticality)],
            ["Maintenance", title(a.maintenance_status)],
            ["Next inspection", day(a.next_inspection_on)],
            ...Object.entries(a.attributes).map(([k, v]) => [label(k)?.label ?? title(k), `${typeof v === "boolean" ? (v ? "Yes" : "No") : typeof v === "object" ? JSON.stringify(v) : String(v)}${label(k)?.unit ? ` ${label(k)!.unit}` : ""}`] as [string, string]),
          ]}
        />
        {a.description && <p className="mt-2 whitespace-pre-line text-sm">{a.description}</p>}
        {!a.geometry && <Note>No position yet. Edit the asset to place it on the map.</Note>}
        {note}
      </Section>
      <Relations asset={a} />
      <Section title={`Inspections (${inspections.length})`}>
        <div className="-mx-3">{inspections.map((i) => <InspectionRow key={i.id} item={i} />)}</div>
      </Section>
      <Section title={`Defects (${defects.length})`}>
        <div className="-mx-3">{defects.map((d) => <DefectRow key={d.id} item={d} />)}</div>
      </Section>
      <Section title={`Maintenance (${tasks.length})`} action={editor && <Button onClick={() => setDialog("task")}>New task</Button>}>
        <div className="-mx-3">{tasks.map((t) => <TaskRow key={t.id} item={t} />)}</div>
      </Section>
      <Attachments type="asset" id={id} />
      <Section title="History">
        <ol className="space-y-1.5 text-sm">
          {history.map((h) => (
            <li key={h.id}>
              {title(h.action)} {h.entity_type}
              {h.detail.changes && <span className="text-soft"> ({Object.keys(h.detail.changes).map(title).join(", ").toLowerCase()})</span>}
              <span className="block text-xs text-soft">
                {moment(h.at)}, {h.user ?? "system"}
              </span>
            </li>
          ))}
        </ol>
      </Section>
      {editor && (
        <div className="p-3">
          <ConfirmButton
            label="Delete asset"
            question="Delete this asset?"
            onConfirm={() =>
              run(async () => {
                await api(`/projects/${project.id}/assets/${id}`, { method: "DELETE" });
                select(null);
                await refresh("assets", "assets.geojson");
              }, "Asset deleted")
            }
          />
        </div>
      )}
      {dialog === "edit" && <AssetDialog asset={a} onClose={() => setDialog(null)} />}
      {dialog === "inspection" && <NewInspection assetId={id} onClose={() => setDialog(null)} />}
      {dialog === "task" && <TaskDialog asset={id} onClose={() => setDialog(null)} />}
    </>
  );
}

function Relations({ asset: a }: { asset: Asset }) {
  const project = useProject();
  const refresh = useRefresh();
  const { select } = useStore();
  const editor = can(project.role, "editor");
  const all = useP<{ items: Asset[] }>("assets?limit=500&sort=code", { enabled: editor }).data?.items ?? [];
  const [f, setF] = useState({ target_id: "", kind: "connected_to" });
  const { busy, note, run } = useAction();
  const parent = all.find((x) => x.id === a.parent_id);
  const go = (id: string, text: string) => (
    <button type="button" className="text-left text-brand underline" onClick={() => select({ type: "asset", id })}>
      {text}
    </button>
  );
  return (
    <Section title="Connections">
      <ul className="space-y-1 text-sm">
        {a.parent_id && <li>Part of {go(a.parent_id, parent ? `${parent.code} ${parent.name}` : "its parent")}</li>}
        {a.children?.map((c) => <li key={c.id}>Contains {go(c.id, `${c.code} ${c.name}`)}</li>)}
        {a.relationships?.map((r) => (
          <li key={r.id} className="flex items-center justify-between gap-2">
            <span>
              {r.direction === "out" ? `${title(r.kind)} ` : ""}
              {go(r.asset.id, `${r.asset.code} ${r.asset.name}`)}
              {r.direction === "in" ? ` ${title(r.kind).toLowerCase()} this` : ""}
            </span>
            {editor && (
              <IconButton
                label={`Remove connection with ${r.asset.code}`}
                onClick={() =>
                  void run(async () => {
                    await api(`/projects/${project.id}/relationships/${r.id}`, { method: "DELETE" });
                    await refresh("assets");
                  })
                }
              >
                <X size={14} />
              </IconButton>
            )}
          </li>
        ))}
      </ul>
      {editor && (
        <details className="mt-2 text-sm">
          <summary className="cursor-pointer">Add a connection</summary>
          <div className="mt-2 space-y-2">
            <Field label="Kind">
              <Select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>
                {["connected_to", "feeds", "supports", "part_of"].map((k) => (
                  <option key={k} value={k}>
                    {title(k)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Asset">
              <Select value={f.target_id} onChange={(e) => setF({ ...f, target_id: e.target.value })}>
                <option value="">Choose</option>
                {all.filter((x) => x.id !== a.id).map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.code} {x.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Button
              disabled={busy || !f.target_id}
              onClick={() =>
                void run(async () => {
                  const url = `/projects/${project.id}/assets/${a.id}`;
                  if (f.kind === "part_of") await api(url, { method: "PATCH", json: { parent_id: f.target_id } });
                  else await api(`${url}/relationships`, { json: f });
                  setF({ ...f, target_id: "" });
                  await refresh("assets");
                })
              }
            >
              Add
            </Button>
          </div>
        </details>
      )}
      {note}
    </Section>
  );
}

/** A part of a model or a map feature: show its data, or the asset registered for it. */
function PartDetails({ selection: s }: { selection: Extract<Selection, { type: "component" | "feature" }> }) {
  const project = useProject();
  const refresh = useRefresh();
  const dataset = useDatasets().data?.find((d) => d.id === s.dataset);
  const known = useAssetMap().data?.features.find((f) => f.properties?.dataset_id === s.dataset && f.properties?.component_id === s.id);
  const part = useP<{ name?: string; type?: string; properties?: Record<string, unknown> }>(`datasets/${s.dataset}/${s.type === "component" ? "components" : "features"}/${encodeURIComponent(s.id)}`);
  const { select } = useStore();
  const { busy, note, run } = useAction();
  const [prefix, setPrefix] = useState("");
  const asset = known?.properties?.id as string | undefined;
  useEffect(() => {
    if (asset) select({ type: "asset", id: asset });
  }, [asset, select]);
  if (asset) return null;
  if (part.error) return <Note kind="error">{errorText(part.error)}</Note>;
  const rows = Object.entries(part.data?.properties ?? {}).filter(([, v]) => v !== null && typeof v !== "object");
  return (
    <>
      <Section title={part.data?.name || s.id}>
        <Rows rows={[["Dataset", dataset?.name ?? "–"], ...(part.data?.type ? [["Class", part.data.type] as [string, string]] : []), ["Identifier", s.id]]} />
        {s.type === "component" && <HidePart dataset={s.dataset} id={s.id} />}
      </Section>
      {can(project.role, "editor") && dataset?.capabilities.includes("components") && (
        <Section title="Not registered as an asset">
          <div className="flex items-end gap-2">
            <Field label="Code prefix">
              <Input value={prefix} onChange={(e) => setPrefix(e.target.value)} />
            </Field>
            <Button
              variant="primary"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  await api(`/projects/${project.id}/datasets/${s.dataset}/register-assets`, { json: { ids: [s.id], code_prefix: prefix } });
                  await refresh("assets", "assets.geojson");
                }, "Asset registered")
              }
            >
              Register as asset
            </Button>
          </div>
          {note}
        </Section>
      )}
      {!!rows.length && (
        <Section title="Properties">
          <Rows rows={rows.map(([k, v]) => [k, String(v)])} />
        </Section>
      )}
    </>
  );
}

/** Hides one part of a model in 3D. The layer settings bring it back. */
function HidePart({ dataset, id }: { dataset: string; id: string }) {
  const project = useProject();
  const layer = useLayers().data?.find((l) => l.dataset_id === dataset);
  const refresh = useRefresh();
  const { busy, note, run } = useAction();
  if (!layer || !can(project.role, "editor")) return null;
  const parts = layer.style.hidden_parts ?? [];
  const send = async (hidden_parts: string[]) => {
    await api(`/projects/${project.id}/layers/${layer.id}`, { method: "PATCH", json: { style: { ...layer.style, hidden_parts } } });
    await refresh("layers");
  };
  return (
    <div className="mt-2">
      <Button
        disabled={busy}
        onClick={() =>
          void run(async () => {
            await send([...parts, id]);
            useStore.getState().select(null);
            useStore.getState().did({ label: "hiding a part", undo: () => send(parts), redo: () => send([...parts, id]) });
          })
        }
      >
        Hide this part
      </Button>
      {note}
    </div>
  );
}
