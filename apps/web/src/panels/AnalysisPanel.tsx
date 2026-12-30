"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Chart } from "@/components/Chart";
import { Button, Check, Empty, Field, Input, Note, Rows, Section, Select, useAction } from "@/components/ui";
import { api, errorText } from "@/lib/api";
import { moment, number, quantity, title } from "@/lib/format";
import { className, toLine, toPolygon } from "@/lib/geo";
import { useAssetMap, useDatasets, useJobs, useProject, useRefresh, useResults, useTools } from "@/lib/queries";
import { useStore } from "@/lib/store";
import { can, type Dataset, type Job, type Position3, type Result, type Tool } from "@/lib/types";
import { ConfirmButton } from "./LayersPanel";
import { ReportButton } from "./InspectPanel";

type Values = Record<string, unknown>;
type Spec = { key: string; label: string; optional?: boolean; hint?: string } & (
  | { type: "dataset"; needs?: string; kind?: Dataset["kind"][]; many?: boolean }
  | { type: "asset" }
  | { type: "line" }
  | { type: "area" }
  | { type: "number"; initial?: number; min?: number; integer?: boolean }
  | { type: "choice"; options: [string, string][] }
  | { type: "flag" }
  | { type: "classes"; of: string }
  | { type: "condition" }
);

const target: Spec = { key: "dataset_id", label: "Search in", type: "dataset", kind: ["vector", "imagery"], optional: true, hint: "Leave empty to search the project's assets." };
const area = (label: string, optional = false): Spec => ({ key: "area", label, type: "area", optional });

/** Inputs of each server tool. A test compares the keys with the API schema. */
export const FORMS: Record<string, Spec[]> = {
  spatial_select: [
    target,
    { key: "geometry", label: "Area", type: "area" },
    { key: "predicate", label: "Relation", type: "choice", options: [["intersects", "Touches or overlaps"], ["within", "Completely inside"], ["contains", "Encloses the area"], ["crosses", "Crosses"], ["touches", "Only touches the edge"]] },
  ],
  bbox_select: [
    target,
    { key: "bbox", label: "Box around", type: "area", hint: "The box that encloses what you draw is used." },
    { key: "min_height_m", label: "Lowest height (m)", type: "number", optional: true },
    { key: "max_height_m", label: "Greatest height (m)", type: "number", optional: true },
  ],
  proximity: [target, { key: "asset_id", label: "Around asset", type: "asset" }, { key: "distance_m", label: "Distance (m)", type: "number", initial: 50, min: 0 }],
  nearest: [target, { key: "asset_id", label: "To asset", type: "asset" }, { key: "k", label: "How many", type: "number", initial: 5, min: 1, integer: true }],
  asset_clearance: [
    { key: "asset_id", label: "From asset", type: "asset" },
    { key: "other_id", label: "To asset", type: "asset" },
    { key: "required_m", label: "Required clearance (m)", type: "number", optional: true, min: 0 },
  ],
  attribute_query: [target, { key: "conditions", label: "Condition", type: "condition" }],
  connectivity: [
    { key: "asset_id", label: "Start at", type: "asset" },
    { key: "direction", label: "Direction", type: "choice", options: [["both", "Both"], ["downstream", "Downstream"], ["upstream", "Upstream"]] },
    { key: "max_depth", label: "Most steps", type: "number", initial: 20, min: 1, integer: true },
  ],
  profile: [
    { key: "dataset_ids", label: "Datasets", type: "dataset", needs: "profile", many: true },
    { key: "line", label: "Line", type: "line" },
    { key: "half_width_m", label: "Use points within (m)", type: "number", initial: 0.5, min: 0 },
    { key: "step_m", label: "Spacing (m)", type: "number", optional: true, min: 0 },
  ],
  cross_section: [
    { key: "dataset_id", label: "Point cloud", type: "dataset", needs: "cross_section" },
    { key: "line", label: "Line", type: "line" },
    { key: "thickness_m", label: "Slice thickness (m)", type: "number", initial: 0.5, min: 0 },
  ],
  volume: [
    { key: "dataset_id", label: "Elevation model", type: "dataset", needs: "volume" },
    area("Outline"),
    { key: "base", label: "Measure from", type: "choice", options: [["perimeter_plane", "Plane fitted to the outline"], ["lowest_edge", "Lowest point of the outline"], ["fixed", "A fixed height"]] },
    { key: "base_height_m", label: "Fixed height (m)", type: "number", optional: true },
  ],
  cut_fill: [
    { key: "before_id", label: "Before", type: "dataset", needs: "cut_fill" },
    { key: "after_id", label: "After", type: "dataset", needs: "cut_fill" },
    area("Limit to area", true),
    { key: "threshold_m", label: "Ignore changes below (m)", type: "number", initial: 0, min: 0 },
  ],
  dem_diff: [
    { key: "before_id", label: "Before", type: "dataset", needs: "dem_diff" },
    { key: "after_id", label: "After", type: "dataset", needs: "dem_diff" },
    area("Limit to area", true),
    { key: "threshold_m", label: "Ignore changes below (m)", type: "number", initial: 0, min: 0 },
  ],
  grid_points: [
    { key: "dataset_id", label: "Point cloud", type: "dataset", needs: "gridding" },
    { key: "cell_m", label: "Cell size (m)", type: "number", initial: 1, min: 0.01 },
    { key: "method", label: "Height per cell", type: "choice", options: [["mean", "Average"], ["min", "Lowest"], ["max", "Highest"]] },
    { key: "classes", label: "Only these classes", type: "classes", of: "dataset_id", hint: "Choose Ground for a terrain model." },
  ],
  clearance: [
    { key: "dataset_id", label: "Point cloud", type: "dataset", needs: "clearance" },
    { key: "line", label: "Axis", type: "line", optional: true, hint: "Draw it in 3D: the heights count. Or choose an asset." },
    { key: "asset_id", label: "Axis from asset", type: "asset", optional: true },
    { key: "required_m", label: "Required clearance (m)", type: "number", initial: 5, min: 0 },
    { key: "classes", label: "Only these classes", type: "classes", of: "dataset_id" },
  ],
  register: [
    { key: "target_id", label: "Reference (stays)", type: "dataset", needs: "change" },
    { key: "source_id", label: "Align this one", type: "dataset", needs: "change" },
    { key: "max_distance_m", label: "Greatest offset to correct (m)", type: "number", optional: true, min: 0 },
  ],
  cloud_change: [
    { key: "before_id", label: "Before", type: "dataset", needs: "change" },
    { key: "after_id", label: "After", type: "dataset", needs: "change" },
    { key: "threshold_m", label: "Threshold (m)", type: "number", optional: true, min: 0, hint: "Empty: derived from survey accuracy and point noise." },
    { key: "method", label: "Distance", type: "choice", options: [["plane", "To the local surface (signed)"], ["nearest", "To the nearest point"]] },
    { key: "align_first", label: "Align the later survey first", type: "flag" },
    { key: "classes", label: "Only these classes", type: "classes", of: "before_id" },
  ],
  cloud_to_mesh: [
    { key: "dataset_id", label: "Point cloud", type: "dataset", needs: "change" },
    { key: "model_id", label: "Model", type: "dataset", kind: ["mesh"] },
    { key: "tolerance_m", label: "Tolerance (m)", type: "number", initial: 0.05, min: 0 },
    { key: "max_distance_m", label: "Ignore points beyond (m)", type: "number", initial: 1, min: 0 },
  ],
};

export function startValues(form: Spec[]): Values {
  const v: Values = {};
  for (const f of form) {
    if (f.type === "number" && f.initial !== undefined) v[f.key] = f.initial;
    if (f.type === "choice") v[f.key] = f.options[0]![0];
    if (f.type === "condition") v[f.key] = [{ field: "", op: "eq", value: "" }];
  }
  return v;
}
export const missing = (form: Spec[], v: Values) =>
  form.filter((f) => !f.optional && !["flag", "classes", "choice"].includes(f.type) && (v[f.key] === undefined || v[f.key] === "" || (Array.isArray(v[f.key]) && !(v[f.key] as unknown[]).length)));

export function AnalysisPanel() {
  const project = useProject();
  const tools = useTools();
  const refresh = useRefresh();
  const results = useResults();
  const [key, setKey] = useState("");
  const [values, setValues] = useState<Values>({});
  const [job, setJob] = useState<string | null>(null);
  const { busy, note, run } = useAction();
  const set = useStore((s) => s.set);
  const tool = tools.data?.find((t) => t.key === key);
  const form = FORMS[key] ?? [];
  const live = useJobs().data?.find((j) => j.id === job);
  const running = !!job && (!live || live.status === "queued" || live.status === "running");
  const show = (id: string) => run(async () => set({ result: await api<Result>(`/projects/${project.id}/results/${id}`) }));

  const start = () =>
    run(async () => {
      const params = Object.fromEntries(Object.entries(values).filter(([, v]) => v !== "" && v !== undefined && !(Array.isArray(v) && !v.length)));
      const r = await api<{ result?: Result; job?: Job }>(`/projects/${project.id}/analysis/${key}`, { json: { params } });
      await refresh("results", "jobs");
      if (r.result) set({ result: r.result });
      else setJob(r.job!.id);
    });
  const groups: [string, (t: Tool) => boolean][] = [
    ["Search", (t) => t.interactive],
    ["Surfaces and volumes", (t) => !t.interactive && t.capability !== "change"],
    ["Change over time", (t) => t.capability === "change"],
  ];

  return (
    <>
      <Section title="Analysis">
        {!project.metric_epsg && <Note kind="warn">Choose an engineering coordinate system in the project settings. Distances and volumes need one.</Note>}
        <div className="space-y-3">
          <Select
            aria-label="Tool"
            value={key}
            onChange={(e) => {
              setKey(e.target.value);
              setValues(startValues(FORMS[e.target.value] ?? []));
              setJob(null);
            }}
          >
            <option value="">Choose a tool</option>
            {groups.map(([label, test]) => (
              <optgroup key={label} label={label}>
                {tools.data?.filter((t) => FORMS[t.key] && test(t)).map((t) => (
                  <option key={t.key} value={t.key} disabled={!t.available}>
                    {t.label}
                    {!t.available && " (not available yet)"}
                  </option>
                ))}
              </optgroup>
            ))}
          </Select>
          {tool && <p className="text-sm text-soft">{tool.description}</p>}
          {form.map((f) => (
            <ToolInput key={`${key}-${f.key}`} spec={f} values={values} set={(v) => setValues((o) => ({ ...o, [f.key]: v }))} />
          ))}
          {note}
          {live?.status === "failed" && <Note kind="error">{live.error}</Note>}
          {running && (
            <div>
              <progress className="h-2 w-full accent-brand" max={1} value={live?.progress} aria-label="Analysis progress" />
              <p className="text-xs text-soft">{live?.message || "Waiting for a worker"}</p>
            </div>
          )}
          {live?.status === "succeeded" && live.result_id && (
            <Button variant="primary" onClick={() => (void show(live.result_id!), setJob(null))}>
              Show result
            </Button>
          )}
          {tool &&
            (can(project.role, "inspector") ? (
              <Button variant={live?.status === "succeeded" ? "plain" : "primary"} disabled={busy || running || !!missing(form, values).length} onClick={() => void start()}>
                {running ? "Running…" : "Run"}
              </Button>
            ) : (
              <p className="text-sm text-soft">Your role can view results but not run tools.</p>
            ))}
        </div>
      </Section>
      <Section title="Results">
        {results.isSuccess && !results.data.length && <Empty>Results are kept here with their inputs and parameters.</Empty>}
        <ul className="-mx-3">
          {results.data?.map((r) => (
            <li key={r.id}>
              <button type="button" className="block w-full px-3 py-1.5 text-left text-sm hover:bg-sunk" onClick={() => void show(r.id)}>
                <span className="block truncate font-medium">{r.name}</span>
                <span className="text-xs text-soft">{moment(r.created_at)}</span>
              </button>
            </li>
          ))}
        </ul>
      </Section>
    </>
  );
}

function ToolInput({ spec: f, values, set }: { spec: Spec; values: Values; set: (v: unknown) => void }) {
  const datasets = useDatasets().data ?? [];
  const assets = useAssetMap().data?.features ?? [];
  const draw = useStore((s) => s.draw);
  const v = values[f.key];
  const label = f.optional ? `${f.label} (optional)` : f.label;
  if (f.type === "flag") return <Check label={f.label} checked={!!v} onChange={(e) => set(e.target.checked)} />;
  if (f.type === "dataset") {
    const fit = datasets.filter((d) => d.status === "ready" && (!f.needs || d.capabilities.includes(f.needs)) && (!f.kind || f.kind.includes(d.kind)));
    if (f.many) {
      const chosen = (v as string[] | undefined) ?? [];
      return (
        <fieldset>
          <legend className="text-xs font-medium text-soft">{label}</legend>
          {fit.map((d) => (
            <Check key={d.id} label={d.name} checked={chosen.includes(d.id)} onChange={(e) => set(e.target.checked ? [...chosen, d.id] : chosen.filter((x) => x !== d.id))} />
          ))}
          {!fit.length && <p className="text-sm text-soft">No suitable dataset.</p>}
        </fieldset>
      );
    }
    return (
      <Field label={label} hint={f.hint ?? (fit.length ? undefined : "No suitable dataset.")}>
        <Select value={(v as string) ?? ""} onChange={(e) => set(e.target.value)}>
          <option value="">{f.optional ? "Assets" : "Choose"}</option>
          {fit.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name}
            </option>
          ))}
        </Select>
      </Field>
    );
  }
  if (f.type === "asset")
    return (
      <Field label={label} hint={assets.length ? undefined : "No asset has a position yet."}>
        <Select value={(v as string) ?? ""} onChange={(e) => set(e.target.value)}>
          <option value="">Choose</option>
          {assets.map((a) => (
            <option key={a.properties!.id as string} value={a.properties!.id as string}>
              {a.properties!.code as string} {a.properties!.name as string}
            </option>
          ))}
        </Select>
      </Field>
    );
  if (f.type === "line" || f.type === "area") {
    const make = (p: Position3[]) => {
      if (f.key !== "bbox") return set(f.type === "line" ? toLine(p) : toPolygon(p));
      const [x, y] = [p.map((c) => c[0]), p.map((c) => c[1])];
      set([Math.min(...x), Math.min(...y), Math.max(...x), Math.max(...y)]);
    };
    return (
      <div className="space-y-1">
        <span className="block text-xs font-medium text-soft">{label}</span>
        <div className="flex items-center gap-2 text-sm">
          <Button onClick={() => draw(f.type === "line" ? "line" : "polygon", make)}>{v ? "Draw again" : "Draw"}</Button>
          {v ? "Set" : "Not set"}
        </div>
        {f.hint && <p className="text-xs text-soft">{f.hint}</p>}
      </div>
    );
  }
  if (f.type === "classes") {
    const present = Object.keys(datasets.find((d) => d.id === values[f.of])?.meta.classes ?? {}).map(Number);
    if (!present.length) return null;
    const chosen = (v as number[] | undefined) ?? [];
    return (
      <fieldset>
        <legend className="text-xs font-medium text-soft">{label} (optional)</legend>
        {present.map((c) => (
          <Check key={c} label={className(c)} checked={chosen.includes(c)} onChange={(e) => set(e.target.checked ? [...chosen, c] : chosen.filter((x) => x !== c))} />
        ))}
        {f.hint && <p className="text-xs text-soft">{f.hint}</p>}
      </fieldset>
    );
  }
  if (f.type === "condition") {
    const c = (v as { field: string; op: string; value?: unknown }[])[0]!;
    const put = (p: Partial<typeof c>) => {
      const n = { ...c, ...p };
      const compares = ["lt", "lte", "gt", "gte"].includes(n.op);
      if (n.op === "exists") delete n.value;
      else if (compares) n.value = Number(n.value) || 0;
      else n.value = typeof n.value === "string" && n.value.trim() !== "" && Number.isFinite(Number(n.value)) && n.op !== "contains" ? Number(n.value) : (n.value ?? "");
      set([n]);
    };
    return (
      <div className="grid grid-cols-[1fr_6.5rem_1fr] items-end gap-2">
        <Field label="Attribute">
          <Input value={c.field} onChange={(e) => put({ field: e.target.value })} />
        </Field>
        <Field label="Test">
          <Select value={c.op} onChange={(e) => put({ op: e.target.value })}>
            {[["eq", "is"], ["ne", "is not"], ["contains", "contains"], ["gt", ">"], ["gte", "≥"], ["lt", "<"], ["lte", "≤"], ["exists", "has a value"]].map(([k, l]) => (
              <option key={k} value={k}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Value">
          <Input disabled={c.op === "exists"} value={String(c.value ?? "")} onChange={(e) => put({ value: e.target.value })} />
        </Field>
      </div>
    );
  }
  if (f.type !== "number")
    return (
      <Field label={label}>
        <Select value={v as string} onChange={(e) => set(e.target.value)}>
          {f.options.map(([k, l]) => (
            <option key={k} value={k}>
              {l}
            </option>
          ))}
        </Select>
      </Field>
    );
  return (
    <Field label={label} hint={f.hint}>
      <Input type="number" min={f.min} step={f.integer ? 1 : "any"} value={(v as number | undefined) ?? ""} onChange={(e) => set(e.target.value === "" ? undefined : Number(e.target.value))} />
    </Field>
  );
}

/** Result sheet: values, plot, table, limitations and provenance. */
export function ResultView({ result: r }: { result: Result }) {
  const project = useProject();
  const refresh = useRefresh();
  const { set, select } = useStore();
  const { busy, note, run } = useAction();
  const flat = Object.entries(r.values).filter(([, v]) => typeof v !== "object" || v === null);
  const nested = Object.entries(r.values).filter(([, v]) => v && typeof v === "object" && !Array.isArray(v)) as [string, Values][];
  const columns = r.table?.length ? Object.keys(r.table[0]!).filter((k) => !["id", "index", "asset_id"].includes(k)) : [];
  const range = r.artifacts.tileset ?? r.artifacts.raster;
  const reviewed = r.tool === "register" && Array.isArray(r.values.matrix);
  return (
    <>
      <Section title={r.name}>
        <Rows rows={flat.map(([k, v]) => { const q = quantity(k, v); return [q.label, q.text]; })} />
        {nested.map(([k, v]) => (
          <div key={k} className="mt-2">
            <h4 className="text-xs font-semibold text-soft">{title(k)}</h4>
            <Rows rows={Object.entries(v).filter(([, x]) => typeof x !== "object").map(([n, x]) => { const q = quantity(n, x); return [q.label, q.text]; })} />
          </div>
        ))}
        {reviewed && can(project.role, "editor") && (
          <div className="mt-3 space-y-1">
            <Button
              variant="primary"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  await api(`/projects/${project.id}/datasets/${r.artifacts.applies_to}/georeference`, { json: { transform: r.values.matrix, method: "registration", quality: r.values.after } });
                  await refresh("datasets", "jobs", "layers");
                }, "Alignment applied. The dataset is being rebuilt.")
              }
            >
              Apply this alignment
            </Button>
            <p className="text-xs text-soft">Check the residuals first. The original file is not changed.</p>
          </div>
        )}
        {note}
      </Section>
      {range && (
        <Section title="Colours on the map">
          <div aria-hidden className="h-3 rounded" style={{ background: "linear-gradient(90deg,#1d4fbf,#9cc3ee,#c4cbcf 48%,#c4cbcf 52%,#f5b98f,#b3261e)" }} />
          <div className="flex justify-between text-xs tabular-nums">
            <span>{number(range.range[0], 2)} m (lower)</span>
            <span>unchanged</span>
            <span>{number(range.range[1], 2)} m (higher)</span>
          </div>
          {r.artifacts.tileset && <p className="mt-1 text-xs text-soft">Dark grey: not seen in the other survey. Purple: nothing nearby to compare with.</p>}
        </Section>
      )}
      {r.series && (
        <Section title="Plot">
          <Chart series={r.series} />
        </Section>
      )}
      {!!r.warnings.length && (
        <Section title="Limits of this result">
          <ul className="list-disc space-y-1 pl-4 text-sm">
            {r.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </Section>
      )}
      {!!columns.length && (
        <Section title={`Found (${r.table!.length})`}>
          <div className="max-h-72 overflow-auto">
            <table className="w-full text-left text-sm">
              <thead className="sticky top-0 bg-white text-xs text-soft">
                <tr>
                  {columns.map((c) => (
                    <th key={c} className="py-1 pr-3 font-medium">
                      {quantity(c, null).label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {r.table!.map((row, i) => (
                  <tr key={i} className="border-t border-line hover:bg-sunk">
                    {columns.map((c, k) => (
                      <td key={c} className="py-1 pr-3 tabular-nums">
                        {k === 0 && row.id && !r.params.dataset_id ? (
                          <button type="button" className="text-left underline" onClick={() => select({ type: "asset", id: String(row.id) })}>
                            {quantity(c, row[c]).text}
                          </button>
                        ) : (
                          quantity(c, row[c]).text
                        )}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Section>
      )}
      <Section title="Export">
        <div className="mb-2 flex flex-wrap gap-2">
          {["json", ...(r.table?.length || r.series ? ["csv"] : []), ...(r.overlay ? ["geojson"] : [])].map((f) => (
            <a key={f} download className="rounded border border-line px-2.5 py-1.5 text-sm hover:bg-sunk" href={`/api/projects/${project.id}/results/${r.id}/export?format=${f}`}>
              {f.toUpperCase()}
            </a>
          ))}
        </div>
        <ReportButton key={r.id} kind="analysis" id={r.id} />
      </Section>
      <Section title="How it was calculated">
        <details className="text-sm">
          <summary className="cursor-pointer">Parameters and sources</summary>
          <pre className="mt-2 max-h-64 overflow-auto rounded bg-sunk p-2 text-xs">{JSON.stringify({ parameters: r.params, provenance: r.provenance }, null, 2)}</pre>
        </details>
        {can(project.role, "editor") && (
          <div className="mt-3">
            <ConfirmButton
              label="Delete result"
              question="Delete this result?"
              onConfirm={() =>
                run(async () => {
                  await api(`/projects/${project.id}/results/${r.id}`, { method: "DELETE" });
                  set({ result: null });
                  await refresh("results");
                }, "Result deleted")
              }
            />
          </div>
        )}
      </Section>
    </>
  );
}

interface Answer {
  text: string;
  references: { type: string; id: string; label: string }[];
  total: number;
  source: string;
  confidence?: string;
  action: { type: string } | null;
}

export function AssistantPanel() {
  const project = useProject();
  const info = useQuery({ queryKey: ["p", project.id, "assistant"], queryFn: () => api<{ model: string | null; tools: { key: string; description: string }[] }>(`/projects/${project.id}/assistant`), staleTime: Infinity });
  const [q, setQ] = useState("");
  const [log, setLog] = useState<{ q: string; a?: Answer; error?: string }[]>([]);
  const { select, draw, set } = useStore();
  const [busy, setBusy] = useState(false);
  const ask = async (question: string, boundary?: unknown) => {
    if (!question.trim()) return;
    setBusy(true);
    setQ("");
    try {
      const a = await api<Answer>(`/projects/${project.id}/assistant`, { json: { question, boundary: boundary ?? null } });
      setLog((l) => [...l, { q: question, a }]);
      if (a.action?.type === "draw_polygon") draw("polygon", (p) => void ask(question, toPolygon(p)));
    } catch (e) {
      setLog((l) => [...l, { q: question, error: errorText(e) }]);
    }
    setBusy(false);
  };
  const open = async (r: Answer["references"][number]) => {
    if (r.type === "asset" || r.type === "defect" || r.type === "dataset") select({ type: r.type, id: r.id });
    else if (r.type === "result") set({ result: await api<Result>(`/projects/${project.id}/results/${r.id}`) });
    else set({ panel: "inspect" });
  };
  return (
    <Section title="Ask about this project">
      <p className="text-sm text-soft">
        {info.data?.model ? `Questions are interpreted by ${info.data.model}, which receives the question text and the list of tools, but no project records.` : "Works offline with fixed rules. No AI model is connected and nothing leaves this server."} Answers always come from recorded data.
      </p>
      <div className="my-3 flex flex-wrap gap-1.5">
        {["Show assets with overdue inspections", "Which assets require maintenance?", "Find assets within an area", "Compare the latest two surveys", "Summarize inspection results"].map((s) => (
          <Button key={s} disabled={busy} onClick={() => void ask(s)}>
            {s}
          </Button>
        ))}
      </div>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void ask(q);
        }}
      >
        <Input aria-label="Question" value={q} maxLength={500} placeholder="e.g. List assets in poor condition" onChange={(e) => setQ(e.target.value)} />
        <Button type="submit" variant="primary" disabled={busy || !q.trim()}>
          Ask
        </Button>
      </form>
      <ol className="mt-3 space-y-3" aria-live="polite">
        {log.toReversed().map((e, i) => (
          <li key={log.length - i} className="border-t border-line pt-2 text-sm">
            <p className="font-medium">{e.q}</p>
            {e.error && <Note kind="error">{e.error}</Note>}
            {e.a && (
              <>
                <p className="mt-1 whitespace-pre-line">{e.a.text}</p>
                <ul className="mt-1">
                  {e.a.references.map((r) => (
                    <li key={r.type + r.id}>
                      <button type="button" className="text-left text-brand underline" onClick={() => void open(r)}>
                        {r.label}
                      </button>
                    </li>
                  ))}
                </ul>
                {e.a.total > e.a.references.length && <p className="text-xs text-soft">{e.a.references.length} of {e.a.total} shown</p>}
                {e.a.confidence && <p className="text-xs text-soft">{title(e.a.confidence)}</p>}
              </>
            )}
          </li>
        ))}
      </ol>
    </Section>
  );
}
