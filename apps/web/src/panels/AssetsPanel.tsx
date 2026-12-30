"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import type { Geometry } from "geojson";
import { Download, Plus, Upload } from "lucide-react";
import { useDeferredValue, useRef, useState } from "react";
import { Button, Check, CustomFields, Dialog, Dot, Empty, Field, FieldEditor, Input, Note, Section, Select, TextArea, useAction } from "@/components/ui";
import { api, errorText } from "@/lib/api";
import { title } from "@/lib/format";
import { CONDITION_COLOR, toLine, toPoint, toPolygon } from "@/lib/geo";
import { useProject, useRefresh, useTypes } from "@/lib/queries";
import { type DrawKind, useStore } from "@/lib/store";
import { type Asset, type AssetType, can, CONDITIONS, type FieldDef, type Position3 } from "@/lib/types";

const PAGE = 50;
const CRITICALITY = ["unknown", "low", "medium", "high"];
const MAINTENANCE = ["none", "planned", "in_progress", "overdue", "out_of_service"];

export function AssetsPanel() {
  const project = useProject();
  const refresh = useRefresh();
  const editor = can(project.role, "editor");
  const [q, setQ] = useState("");
  const query = useDeferredValue(q);
  const [f, setF] = useState({ condition: "", type_id: "", criticality: "", overdue: false });
  const [group, setGroup] = useState<"" | "type" | "condition">("");
  const [page, setPage] = useState(0);
  const [creating, setCreating] = useState(false);
  const [types, setTypes] = useState(false);
  const [bulk, setBulk] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const { selection, select, checked, set } = useStore();
  const typeList = useTypes().data ?? [];
  const { note, run, busy } = useAction();
  const params = new URLSearchParams({ limit: String(PAGE), offset: String(page * PAGE), sort: "code" });
  if (query) params.set("q", query);
  for (const k of ["condition", "type_id", "criticality"] as const) if (f[k]) params.set(k, f[k]);
  if (f.overdue) params.set("overdue", "true");
  const list = useQuery({
    queryKey: ["p", project.id, "assets", params.toString()],
    queryFn: () => api<{ total: number; items: Asset[] }>(`/projects/${project.id}/assets?${params}`),
    placeholderData: keepPreviousData,
  });
  const items = list.data?.items ?? [];
  const typeName = (id: string | null) => typeList.find((t) => t.id === id)?.name ?? "No type";
  const groups = group ? Object.entries(Object.groupBy(items, (a) => (group === "type" ? typeName(a.type_id) : title(a.condition)))) : [["", items] as const];
  const filter = (p: Partial<typeof f>) => (setPage(0), setF({ ...f, ...p }));

  return (
    <>
      <Section
        title="Assets"
        action={
          editor && (
            <Button variant="primary" onClick={() => setCreating(true)}>
              <Plus size={14} /> New
            </Button>
          )
        }
      >
        <div className="space-y-2">
          <Input type="search" aria-label="Search assets" placeholder="Search code, name or description" value={q} onChange={(e) => (setPage(0), setQ(e.target.value))} />
          <div className="grid grid-cols-2 gap-2">
            <Select aria-label="Filter by type" value={f.type_id} onChange={(e) => filter({ type_id: e.target.value })}>
              <option value="">All types</option>
              {typeList.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </Select>
            <Select aria-label="Filter by condition" value={f.condition} onChange={(e) => filter({ condition: e.target.value })}>
              <option value="">Any condition</option>
              {CONDITIONS.map((c) => (
                <option key={c} value={c}>
                  {title(c)}
                </option>
              ))}
            </Select>
            <Select aria-label="Filter by criticality" value={f.criticality} onChange={(e) => filter({ criticality: e.target.value })}>
              <option value="">Any criticality</option>
              {CRITICALITY.map((c) => (
                <option key={c} value={c}>
                  {title(c)}
                </option>
              ))}
            </Select>
            <Select aria-label="Group by" value={group} onChange={(e) => setGroup(e.target.value as typeof group)}>
              <option value="">Not grouped</option>
              <option value="type">Group by type</option>
              <option value="condition">Group by condition</option>
            </Select>
          </div>
          <Check label="Inspection overdue" checked={f.overdue} onChange={(e) => filter({ overdue: e.target.checked })} />
        </div>
      </Section>
      {list.isError && <Note kind="error">{errorText(list.error)}</Note>}
      {list.isSuccess && !items.length && <Empty>{list.data.total || q || f.condition || f.type_id || f.criticality || f.overdue ? "No asset matches." : "No assets yet. Create one, import a table, or register model components."}</Empty>}
      {groups.map(([name, rows]) => (
        <div key={name}>
          {name && (
            <h4 className="bg-sunk px-3 py-1 text-xs font-semibold text-soft">
              {name} ({rows!.length} on this page)
            </h4>
          )}
          <ul className="divide-y divide-line">
            {rows!.map((a) => (
              <li key={a.id} className={`flex items-center gap-2 px-3 ${selection?.type === "asset" && selection.id === a.id ? "bg-brand/10" : "hover:bg-sunk"}`}>
                {editor && <input type="checkbox" aria-label={`Select ${a.code}`} className="size-4 accent-brand" checked={checked.includes(a.id)} onChange={(e) => set({ checked: e.target.checked ? [...checked, a.id] : checked.filter((x) => x !== a.id) })} />}
                <button type="button" className="flex min-w-0 flex-1 items-center gap-2 py-1.5 text-left text-sm" onClick={() => select({ type: "asset", id: a.id })}>
                  <Dot color={CONDITION_COLOR[a.condition]!} />
                  <span className="min-w-0 flex-1 truncate">
                    <span className="font-medium">{a.code}</span> {a.name}
                  </span>
                  <span className="shrink-0 text-xs capitalize text-soft">{a.condition}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {(list.data?.total ?? 0) > PAGE && (
        <div className="flex items-center justify-between px-3 py-2 text-sm">
          <Button disabled={!page} onClick={() => setPage(page - 1)}>
            Previous
          </Button>
          <span>
            {page * PAGE + 1}–{Math.min((page + 1) * PAGE, list.data!.total)} of {list.data!.total}
          </span>
          <Button disabled={(page + 1) * PAGE >= list.data!.total} onClick={() => setPage(page + 1)}>
            Next
          </Button>
        </div>
      )}
      <div className="space-y-2 border-t border-line p-3">
        {note}
        {checked.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span>{checked.length} selected</span>
            <Button onClick={() => setBulk(true)}>Change together</Button>
            <Button variant="quiet" onClick={() => set({ checked: [] })}>
              Clear
            </Button>
          </div>
        )}
        <div className="flex flex-wrap gap-2">
          {editor && (
            <Button disabled={busy} onClick={() => input.current?.click()}>
              <Upload size={14} /> Import table
            </Button>
          )}
          <input
            ref={input}
            type="file"
            hidden
            accept=".csv,text/csv"
            aria-label="Asset table"
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (!file) return;
              const body = new FormData();
              body.append("file", file);
              void run(async () => {
                const r = await api<{ created: number; updated: number }>(`/projects/${project.id}/assets/import`, { body });
                await refresh("assets", "assets.geojson");
                useStore.getState().notify(`${r.created} created, ${r.updated} updated`);
              });
            }}
          />
          {["csv", "geojson", "gpkg"].map((x) => (
            <a key={x} className="inline-flex items-center gap-1 rounded border border-line px-2.5 py-1.5 text-sm hover:bg-sunk" href={`/api/projects/${project.id}/assets/export?format=${x}`} download>
              <Download size={14} /> {x.toUpperCase()}
            </a>
          ))}
          {editor && <Button onClick={() => setTypes(true)}>Asset types</Button>}
        </div>
      </div>
      {creating && <AssetDialog onClose={() => setCreating(false)} />}
      {types && <TypesDialog onClose={() => setTypes(false)} />}
      {bulk && <BulkDialog onClose={() => setBulk(false)} />}
    </>
  );
}

const asOption = (l: string[]) =>
  l.map((c) => (
    <option key={c} value={c}>
      {title(c)}
    </option>
  ));

/** Create or edit. `initial` pre-fills a link to a model component picked in the 3D view. */
export function AssetDialog({ asset, initial, onClose }: { asset?: Asset; initial?: Partial<Asset>; onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const types = useTypes().data ?? [];
  const { busy, note, run } = useAction();
  const { drawing, draw, select } = useStore();
  const start = { code: "", name: "", description: "", type_id: null, parent_id: null, condition: "unknown", criticality: "unknown", maintenance_status: "none", attributes: {}, next_inspection_on: null, geometry: null, ...initial, ...asset } as Asset;
  const [a, setA] = useState(start);
  const fields = types.find((t) => t.id === a.type_id)?.fields ?? [];
  const put = (p: Partial<Asset>) => setA((x) => ({ ...x, ...p }));
  const pick = (kind: DrawKind, make: (p: Position3[]) => Geometry) => draw(kind, (p) => put({ geometry: make(p) }));

  const save = () =>
    run(async () => {
      const keys = ["code", "name", "description", "type_id", "condition", "criticality", "maintenance_status", "attributes", "next_inspection_on", "geometry"] as const;
      const body = Object.fromEntries(keys.map((k) => [k, a[k]]));
      const url = `/projects/${project.id}/assets`;
      const reload = () => refresh("assets", "assets.geojson");
      if (asset) {
        const changed = Object.fromEntries(keys.filter((k) => JSON.stringify(a[k]) !== JSON.stringify(asset[k])).map((k) => [k, a[k]]));
        const old = Object.fromEntries(Object.keys(changed).map((k) => [k, asset[k as keyof Asset]]));
        const send = async (p: object) => {
          await api(`${url}/${asset.id}`, { method: "PATCH", json: p });
          await reload();
        };
        // The revision makes the server refuse the change if someone else edited the asset meanwhile.
        await send({ ...changed, revision: asset.revision });
        useStore.getState().did({ label: `edit of ${asset.code}`, undo: () => send(old), redo: () => send(changed) });
      } else {
        const made = await api<Asset>(url, { json: { ...body, dataset_id: a.dataset_id ?? null, component_id: a.component_id ?? null } });
        await reload();
        select({ type: "asset", id: made.id });
      }
      onClose();
    }, asset ? "Asset saved" : "Asset created");

  // The form steps aside while its position is being drawn, and keeps what was typed.
  if (drawing) return null;
  return (
    <Dialog title={asset ? `Edit ${asset.code}` : "New asset"} open onClose={onClose}>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <div className="grid grid-cols-[8rem_1fr] gap-3">
          <Field label="Code">
            <Input required maxLength={100} value={a.code} onChange={(e) => put({ code: e.target.value })} />
          </Field>
          <Field label="Name">
            <Input required maxLength={300} value={a.name} onChange={(e) => put({ name: e.target.value })} />
          </Field>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Type">
            <Select value={a.type_id ?? ""} onChange={(e) => put({ type_id: e.target.value || null })}>
              <option value="">No type</option>
              {types.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Condition">
            <Select value={a.condition} onChange={(e) => put({ condition: e.target.value as Asset["condition"] })}>
              {asOption(CONDITIONS)}
            </Select>
          </Field>
          <Field label="Criticality">
            <Select value={a.criticality} onChange={(e) => put({ criticality: e.target.value as Asset["criticality"] })}>
              {asOption(CRITICALITY)}
            </Select>
          </Field>
          <Field label="Maintenance">
            <Select value={a.maintenance_status} onChange={(e) => put({ maintenance_status: e.target.value })}>
              {asOption(MAINTENANCE)}
            </Select>
          </Field>
          <Field label="Next inspection">
            <Input type="date" value={a.next_inspection_on ?? ""} onChange={(e) => put({ next_inspection_on: e.target.value || null })} />
          </Field>
        </div>
        <CustomFields fields={fields} values={a.attributes} onChange={(attributes) => put({ attributes })} />
        <Field label="Description">
          <TextArea value={a.description} onChange={(e) => put({ description: e.target.value })} />
        </Field>
        <fieldset className="space-y-1.5">
          <legend className="text-xs font-medium text-soft">Position</legend>
          <p className="text-sm">{a.geometry ? `${a.geometry.type} set` : a.component_id ? "Taken from the model component" : "Not set"}</p>
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => pick("point", (p) => toPoint(p[0]!))}>Set point on map</Button>
            <Button onClick={() => pick("line", toLine)}>Draw line</Button>
            <Button onClick={() => pick("polygon", toPolygon)}>Draw area</Button>
            {a.geometry && <Button onClick={() => put({ geometry: null })}>Remove</Button>}
          </div>
        </fieldset>
        {note}
        <div className="flex justify-end">
          <Button variant="primary" type="submit" disabled={busy}>
            {asset ? "Save" : "Create asset"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function BulkDialog({ onClose }: { onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const { checked, set } = useStore();
  const types = useTypes().data ?? [];
  const [f, setF] = useState<Record<string, string>>({});
  const { busy, note, run } = useAction();
  const values = Object.fromEntries(Object.entries(f).filter(([, v]) => v));
  const choice = (k: string, label: string, options: [string, string][]) => (
    <Field label={label}>
      <Select value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })}>
        <option value="">Leave as it is</option>
        {options.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </Select>
    </Field>
  );
  const o = (l: string[]) => l.map((x) => [x, title(x)] as [string, string]);
  return (
    <Dialog title={`Change ${checked.length} assets`} open onClose={onClose}>
      <div className="space-y-3">
        {choice("type_id", "Type", types.map((t) => [t.id, t.name]))}
        {choice("condition", "Condition", o(CONDITIONS))}
        {choice("criticality", "Criticality", o(CRITICALITY))}
        {choice("maintenance_status", "Maintenance", o(MAINTENANCE))}
        <Field label="Next inspection">
          <Input type="date" value={f.next_inspection_on ?? ""} onChange={(e) => setF({ ...f, next_inspection_on: e.target.value })} />
        </Field>
        {note}
        <div className="flex justify-end">
          <Button
            variant="primary"
            disabled={busy || !Object.keys(values).length}
            onClick={async () => {
              if (await run(() => api(`/projects/${project.id}/assets/bulk`, { json: { ids: checked, ...values } }), "Assets changed")) {
                set({ checked: [] });
                await refresh("assets", "assets.geojson");
                onClose();
              }
            }}
          >
            Apply
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function TypesDialog({ onClose }: { onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const types = useTypes().data ?? [];
  const { busy, note, run } = useAction();
  const blank = { id: "", name: "", color: "#4f8cff", fields: [] as FieldDef[] };
  const [t, setT] = useState<AssetType>(blank);
  const url = `/projects/${project.id}/asset-types`;
  return (
    <Dialog title="Asset types" open onClose={onClose} wide>
      <div className="grid gap-4 md:grid-cols-[14rem_1fr]">
        <ul className="space-y-1">
          {types.map((x) => (
            <li key={x.id}>
              <Button variant="quiet" className="w-full !justify-start" onClick={() => setT(x)}>
                <Dot color={x.color} /> {x.name}
              </Button>
            </li>
          ))}
          <li>
            <Button onClick={() => setT(blank)}>
              <Plus size={14} /> New type
            </Button>
          </li>
        </ul>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              const { id, ...body } = t;
              setT(await api<AssetType>(id ? `${url}/${id}` : url, { method: id ? "PUT" : "POST", json: body }));
              await refresh("asset-types", "assets.geojson");
            }, "Asset type saved");
          }}
        >
          <div className="grid grid-cols-[1fr_6rem] gap-3">
            <Field label="Name">
              <Input required value={t.name} onChange={(e) => setT({ ...t, name: e.target.value })} />
            </Field>
            <Field label="Map colour">
              <Input type="color" className="h-[34px] !p-0.5" value={t.color} onChange={(e) => setT({ ...t, color: e.target.value })} />
            </Field>
          </div>
          <FieldEditor fields={t.fields} onChange={(fields) => setT({ ...t, fields })} />
          {note}
          <div className="flex justify-end gap-2">
            {t.id && (
              <Button
                variant="danger"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    await api(`${url}/${t.id}`, { method: "DELETE" });
                    setT(blank);
                    await refresh("asset-types");
                  }, "Asset type deleted")
                }
              >
                Delete
              </Button>
            )}
            <Button variant="primary" type="submit" disabled={busy}>
              Save type
            </Button>
          </div>
        </form>
      </div>
    </Dialog>
  );
}
