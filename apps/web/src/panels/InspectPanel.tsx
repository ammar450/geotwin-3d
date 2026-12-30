"use client";

import { Paperclip, Plus } from "lucide-react";
import { useRef, useState } from "react";
import { Button, CustomFields, Dialog, Empty, Field, FieldEditor, Input, Note, Section, Select, TextArea, useAction } from "@/components/ui";
import { api, errorText } from "@/lib/api";
import { day, title } from "@/lib/format";
import { boundsOf, toPoint } from "@/lib/geo";
import { useDefects, useInspections, useP, usePeople, useProject, useRefresh, useTasks, useTemplates } from "@/lib/queries";
import { useStore } from "@/lib/store";
import { can, CONDITIONS, type Defect, type FieldDef, type Inspection, SEVERITIES, type Severity, type Task, type Template } from "@/lib/types";

type Workflow = Record<"inspection" | "defect" | "task", Record<string, string[]>>;
const useFlow = () => useP<Workflow>("workflow").data;
const HEADS = ["inspections", "defects", "tasks", "assets", "assets.geojson"];
const DONE = ["verified", "rejected", "cancelled"];

const severityTone: Record<Severity, string> = { low: "text-soft", medium: "text-warn", high: "text-bad", critical: "text-bad font-semibold" };

export function InspectPanel() {
  const project = useProject();
  const [tab, setTab] = useState<"inspections" | "defects" | "tasks">("inspections");
  const [templates, setTemplates] = useState(false);
  const inspections = useInspections();
  const defects = useDefects();
  const tasks = useTasks();
  const failed = [inspections, defects, tasks].find((x) => x.isError);
  return (
    <>
      <div role="tablist" aria-label="Records" className="flex border-b border-line px-2">
        {(["inspections", "defects", "tasks"] as const).map((k) => (
          <button key={k} type="button" role="tab" aria-selected={tab === k} onClick={() => setTab(k)} className={`-mb-px border-b-2 px-2.5 py-2 text-sm capitalize ${tab === k ? "border-brand font-medium" : "border-transparent text-soft"}`}>
            {k} {k === "inspections" ? inspections.data?.length : k === "defects" ? defects.data?.filter((d) => !DONE.includes(d.status)).length : tasks.data?.filter((t) => !DONE.includes(t.status)).length}
          </button>
        ))}
      </div>
      {failed && <Note kind="error">{errorText(failed.error)}</Note>}
      {tab === "inspections" && (inspections.data?.length ? inspections.data.map((i) => <InspectionRow key={i.id} item={i} />) : <Empty>No inspections yet. Select an asset, then choose “New inspection”.</Empty>)}
      {tab === "defects" && (defects.data?.length ? defects.data.map((d) => <DefectRow key={d.id} item={d} />) : <Empty>No defects recorded. Add them from an inspection in progress.</Empty>)}
      {tab === "tasks" && (tasks.data?.length ? tasks.data.map((t) => <TaskRow key={t.id} item={t} />) : <Empty>No maintenance tasks. Create one from a defect or an asset.</Empty>)}
      {can(project.role, "editor") && (
        <div className="p-3">
          <Button onClick={() => setTemplates(true)}>Inspection templates</Button>
        </div>
      )}
      {templates && <TemplatesDialog onClose={() => setTemplates(false)} />}
    </>
  );
}

const Row = ({ onClick, head, side, children }: { onClick: () => void; head: string; side: React.ReactNode; children: React.ReactNode }) => (
  <button type="button" onClick={onClick} className="block w-full border-b border-line px-3 py-2 text-left hover:bg-sunk">
    <span className="flex justify-between gap-2 text-sm">
      <span className="truncate font-medium">{head}</span>
      <span className="shrink-0">{side}</span>
    </span>
    <span className="block truncate text-xs text-soft">{children}</span>
  </button>
);

export function InspectionRow({ item: i }: { item: Inspection }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Row onClick={() => setOpen(true)} head={i.title} side={title(i.status)}>
        {[i.asset_name, day(i.inspected_on), i.condition].filter(Boolean).join(" · ")}
      </Row>
      {open && <InspectionDialog id={i.id} onClose={() => setOpen(false)} />}
    </>
  );
}
export function DefectRow({ item: d }: { item: Defect }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Row onClick={() => setOpen(true)} head={d.title} side={<span className={severityTone[d.severity]}>{title(d.severity)}</span>}>
        {[d.asset_name, title(d.status), d.classification].filter(Boolean).join(" · ")}
      </Row>
      {open && <DefectDialog defect={d} onClose={() => setOpen(false)} />}
    </>
  );
}
export function TaskRow({ item: t }: { item: Task }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Row onClick={() => setOpen(true)} head={t.title} side={t.overdue ? <span className="font-semibold text-bad">Overdue</span> : title(t.status)}>
        {[t.asset_name, t.due_on ? `due ${day(t.due_on)}` : "no due date", t.priority].filter(Boolean).join(" · ")}
      </Row>
      {open && <TaskDialog task={t} onClose={() => setOpen(false)} />}
    </>
  );
}

const Steps = ({ from, flow, busy, onStep }: { from: string; flow?: Record<string, string[]>; busy: boolean; onStep: (s: string) => void }) => (
  <div className="flex flex-wrap items-center gap-2 text-sm">
    <span>
      Status: <strong>{title(from)}</strong>
    </span>
    {(flow?.[from] ?? []).map((s) => (
      <Button key={s} disabled={busy} variant={["cancelled", "rejected"].includes(s) ? "danger" : "plain"} onClick={() => onStep(s)}>
        {title(s)}
      </Button>
    ))}
  </div>
);

export function NewInspection({ assetId, onClose }: { assetId: string; onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const templates = useTemplates().data ?? [];
  const [f, setF] = useState({ title: "", template_id: "", notes: "" });
  const [made, setMade] = useState<string | null>(null);
  const { busy, note, run } = useAction();
  if (made) return <InspectionDialog id={made} onClose={onClose} />;
  return (
    <Dialog title="New inspection" open onClose={onClose}>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            const i = await api<Inspection>(`/projects/${project.id}/inspections`, { json: { ...f, asset_id: assetId, template_id: f.template_id || null } });
            await refresh(...HEADS);
            setMade(i.id);
          });
        }}
      >
        <Field label="Title">
          <Input required autoFocus value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} />
        </Field>
        <Field label="Template">
          <Select value={f.template_id} onChange={(e) => setF({ ...f, template_id: e.target.value })}>
            <option value="">No template</option>
            {templates.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </Select>
        </Field>
        {note}
        <div className="flex justify-end">
          <Button type="submit" variant="primary" disabled={busy}>
            Create inspection
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function InspectionDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const flow = useFlow();
  const { data: i, error } = useP<Inspection>(`inspections/${id}`);
  const template = useTemplates().data?.find((t) => t.id === i?.template_id);
  const [draft, setDraft] = useState<Partial<Inspection>>({});
  const [adding, setAdding] = useState(false);
  const { busy, note, run } = useAction();
  const drawing = useStore((s) => s.drawing);
  const v = { ...i, ...draft } as Inspection;
  const open = i && ["draft", "in_progress"].includes(i.status);
  const edit = !!open && can(project.role, "inspector");
  const send = (json: object) =>
    run(async () => {
      await api(`/projects/${project.id}/inspections/${id}`, { method: "PATCH", json });
      setDraft({});
      await refresh(...HEADS);
    });
  if (adding && i) return <DefectDialog asset={i.asset_id} inspection={i.id} classes={template?.defect_classes} onClose={() => setAdding(false)} />;
  if (drawing) return null;
  return (
    <Dialog title={i?.title ?? "Inspection"} open onClose={onClose} wide>
      {error && <Note kind="error">{errorText(error)}</Note>}
      {i && (
        <div className="grid gap-5 md:grid-cols-2">
          <div className="space-y-3">
            <Steps from={i.status} flow={flow?.inspection} busy={busy} onStep={(status) => void send({ ...draft, status })} />
            {note}
            <div className="grid grid-cols-2 gap-3">
              <Field label="Inspected on">
                <Input type="date" disabled={!edit} value={v.inspected_on ?? ""} onChange={(e) => setDraft({ ...draft, inspected_on: e.target.value || null })} />
              </Field>
              <Field label="Condition found">
                <Select disabled={!edit} value={v.condition ?? ""} onChange={(e) => setDraft({ ...draft, condition: (e.target.value || null) as Inspection["condition"] })}>
                  <option value="">Not rated</option>
                  {CONDITIONS.filter((c) => c !== "unknown").map((c) => (
                    <option key={c} value={c}>
                      {title(c)}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            <fieldset disabled={!edit} className="space-y-3">
              {template && <CustomFields fields={template.fields} values={v.answers} onChange={(answers) => setDraft({ ...draft, answers })} />}
              <Field label="Notes">
                <TextArea rows={4} value={v.notes} onChange={(e) => setDraft({ ...draft, notes: e.target.value })} />
              </Field>
            </fieldset>
            {edit && (
              <Button variant="primary" disabled={busy || !Object.keys(draft).length} onClick={() => void send(draft)}>
                Save
              </Button>
            )}
          </div>
          <div>
            <Section title="Defects" action={edit && <Button onClick={() => setAdding(true)}><Plus size={14} /> Add defect</Button>}>
              <div className="-mx-3">{i.defects?.length ? i.defects.map((d) => <DefectRow key={d.id} item={d} />) : <Empty>None recorded.</Empty>}</div>
            </Section>
            <Attachments type="inspection" id={i.id} />
            <Section title="Report">
              <ReportButton kind="inspection" id={i.id} />
            </Section>
          </div>
        </div>
      )}
    </Dialog>
  );
}

export function ReportButton({ kind, id }: { kind: "inspection" | "analysis" | "inventory"; id?: string }) {
  const project = useProject();
  const refresh = useRefresh();
  const { busy, note, run } = useAction();
  const [link, setLink] = useState<string | null>(null);
  if (!can(project.role, "inspector")) return <p className="text-sm text-soft">Your role cannot create reports.</p>;
  return (
    <div className="space-y-2">
      {link ? (
        <a className="text-sm font-medium text-brand underline" href={link} target="_blank" rel="noreferrer">
          Open PDF report
        </a>
      ) : (
        <Button
          disabled={busy}
          onClick={() =>
            void run(async () => {
              const r = await api<{ id: string }>(`/projects/${project.id}/reports`, { json: { kind, entity_id: id ?? null } });
              setLink(`/api/projects/${project.id}/reports/${r.id}`);
              await refresh("reports");
            })
          }
        >
          {busy ? "Creating…" : "Create PDF report"}
        </Button>
      )}
      {note}
    </div>
  );
}

export function Attachments({ type, id }: { type: "asset" | "inspection" | "defect" | "task"; id: string }) {
  const project = useProject();
  const refresh = useRefresh();
  const path = `attachments?entity_type=${type}&entity_id=${id}`;
  const list = useP<{ id: string; filename: string; content_type: string }[]>(path).data ?? [];
  const input = useRef<HTMLInputElement>(null);
  const { busy, note, run } = useAction();
  return (
    <Section
      title="Photos and files"
      action={
        can(project.role, "inspector") && (
          <Button disabled={busy} onClick={() => input.current?.click()}>
            <Paperclip size={14} /> Attach
          </Button>
        )
      }
    >
      <input
        ref={input}
        hidden
        type="file"
        aria-label="File to attach"
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (!file) return;
          const body = new FormData();
          body.append("file", file);
          void run(async () => {
            await api(`/projects/${project.id}/${path}`, { body });
            await refresh("attachments");
          });
        }}
      />
      {note}
      {!list.length && <p className="text-sm text-soft">Nothing attached.</p>}
      <ul className="flex flex-wrap gap-2">
        {list.map((a) => {
          const url = `/api/projects/${project.id}/attachments/${a.id}`;
          return (
            <li key={a.id}>
              <a href={url} target="_blank" rel="noreferrer" className="block text-xs underline">
                {a.content_type.startsWith("image/") ? (
                  // eslint-disable-next-line @next/next/no-img-element -- private file behind the session cookie
                  <img src={url} alt={a.filename} className="size-20 rounded border border-line object-cover" />
                ) : (
                  a.filename
                )}
              </a>
            </li>
          );
        })}
      </ul>
    </Section>
  );
}

function DefectDialog({ defect, asset, inspection, classes, onClose }: { defect?: Defect; asset?: string; inspection?: string; classes?: string[]; onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const flow = useFlow();
  const { drawing, draw, select, flyTo } = useStore();
  const { busy, note, run } = useAction();
  const [task, setTask] = useState(false);
  const [f, setF] = useState<Defect>(defect ?? ({ title: "", classification: "", severity: "medium", description: "", dimensions: {}, geometry: null } as unknown as Defect));
  const edit = can(project.role, "inspector");
  const body = { title: f.title, classification: f.classification, severity: f.severity, description: f.description, dimensions: f.dimensions, geometry: f.geometry };
  const size = (k: string, label: string) => (
    <Field label={label}>
      <Input
        type="number"
        step="any"
        min="0"
        value={f.dimensions[k] ?? ""}
        onChange={(e) => {
          const d = { ...f.dimensions };
          if (e.target.value === "") delete d[k];
          else d[k] = Number(e.target.value);
          setF({ ...f, dimensions: d });
        }}
      />
    </Field>
  );
  if (task && defect) return <TaskDialog asset={defect.asset_id} defect={defect} onClose={onClose} />;
  if (drawing) return null;
  return (
    <Dialog title={defect ? defect.title : "Record defect"} open onClose={onClose}>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            const url = `/projects/${project.id}/defects`;
            if (defect) await api(`${url}/${defect.id}`, { method: "PATCH", json: body });
            else await api(url, { json: { ...body, asset_id: asset, inspection_id: inspection } });
            await refresh(...HEADS);
            onClose();
          }, "Defect saved");
        }}
      >
        {defect && (
          <Steps
            from={defect.status}
            flow={edit ? flow?.defect : undefined}
            busy={busy}
            onStep={(status) =>
              void run(async () => {
                await api(`/projects/${project.id}/defects/${defect.id}`, { method: "PATCH", json: { status } });
                await refresh(...HEADS);
                onClose();
              })
            }
          />
        )}
        <fieldset disabled={!edit} className="space-y-3">
          <Field label="Title">
            <Input required value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Class">
              {classes?.length ? (
                <Select value={f.classification} onChange={(e) => setF({ ...f, classification: e.target.value })}>
                  <option value="">Not classified</option>
                  {classes.map((c) => (
                    <option key={c}>{c}</option>
                  ))}
                </Select>
              ) : (
                <Input value={f.classification} onChange={(e) => setF({ ...f, classification: e.target.value })} />
              )}
            </Field>
            <Field label="Severity">
              <Select value={f.severity} onChange={(e) => setF({ ...f, severity: e.target.value as Severity })}>
                {SEVERITIES.map((s) => (
                  <option key={s} value={s}>
                    {title(s)}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <div className="grid grid-cols-3 gap-3">
            {size("length_mm", "Length (mm)")}
            {size("width_mm", "Width (mm)")}
            {size("depth_mm", "Depth (mm)")}
          </div>
          <Field label="Description">
            <TextArea value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} />
          </Field>
          <div className="flex items-center gap-2 text-sm">
            <Button onClick={() => draw("point", (p) => setF((x) => ({ ...x, geometry: toPoint(p[0]!) })))}>Mark position</Button>
            {f.geometry ? "Position set" : "No position yet"}
          </div>
        </fieldset>
        {note}
        <div className="flex justify-end gap-2">
          {defect?.geometry && (
            <Button
              onClick={() => {
                flyTo(boundsOf([defect.geometry!], 5));
                select({ type: "defect", id: defect.id });
                onClose();
              }}
            >
              Show on map
            </Button>
          )}
          {defect && can(project.role, "editor") && <Button onClick={() => setTask(true)}>Create task</Button>}
          {edit && (
            <Button type="submit" variant="primary" disabled={busy}>
              Save defect
            </Button>
          )}
        </div>
      </form>
      {defect && <Attachments type="defect" id={defect.id} />}
    </Dialog>
  );
}

export function TaskDialog({ task, asset, defect, onClose }: { task?: Task; asset?: string; defect?: Defect; onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const flow = useFlow();
  const people = usePeople().data ?? [];
  const { busy, note, run } = useAction();
  const [f, setF] = useState({
    title: task?.title ?? (defect ? `Repair: ${defect.title}` : ""),
    description: task?.description ?? "",
    priority: task?.priority ?? defect?.severity ?? ("medium" as Severity),
    assignee_id: task?.assignee_id ?? "",
    due_on: task?.due_on ?? "",
    resolution: task?.resolution ?? "",
  });
  const editor = can(project.role, "editor");
  const finish = async () => {
    await refresh(...HEADS);
    onClose();
  };
  return (
    <Dialog title={task ? task.title : "New maintenance task"} open onClose={onClose}>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            const { resolution, ...rest } = f;
            const json = { ...rest, assignee_id: f.assignee_id || null, due_on: f.due_on || null };
            if (task) await api(`/projects/${project.id}/tasks/${task.id}`, { method: "PATCH", json: { ...json, resolution } });
            else await api(`/projects/${project.id}/tasks`, { json: { ...json, asset_id: asset, defect_id: defect?.id ?? null } });
            await finish();
          }, "Task saved");
        }}
      >
        {task && (
          <>
            <Steps
              from={task.status}
              flow={can(project.role, "inspector") ? flow?.task : undefined}
              busy={busy}
              onStep={(status) =>
                void run(async () => {
                  await api(`/projects/${project.id}/tasks/${task.id}`, { method: "PATCH", json: { status, ...(f.resolution !== task.resolution ? { resolution: f.resolution } : {}) } });
                  await finish();
                })
              }
            />
            {["in_progress", "resolved", "verified"].includes(task.status) && (
              <Field label="What was done">
                <TextArea value={f.resolution} disabled={task.status !== "in_progress"} onChange={(e) => setF({ ...f, resolution: e.target.value })} />
              </Field>
            )}
          </>
        )}
        <fieldset disabled={!editor} className="space-y-3">
          <Field label="Title">
            <Input required value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} />
          </Field>
          <div className="grid grid-cols-3 gap-3">
            <Field label="Priority">
              <Select value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value as Severity })}>
                {SEVERITIES.map((s) => (
                  <option key={s} value={s}>
                    {title(s)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Assigned to">
              <Select value={f.assignee_id} onChange={(e) => setF({ ...f, assignee_id: e.target.value })}>
                <option value="">Nobody</option>
                {people.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Due">
              <Input type="date" value={f.due_on} onChange={(e) => setF({ ...f, due_on: e.target.value })} />
            </Field>
          </div>
          <Field label="Description">
            <TextArea value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} />
          </Field>
        </fieldset>
        {note}
        {editor && (
          <div className="flex justify-end">
            <Button type="submit" variant="primary" disabled={busy}>
              Save task
            </Button>
          </div>
        )}
      </form>
    </Dialog>
  );
}

function TemplatesDialog({ onClose }: { onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const list = useTemplates().data ?? [];
  const blank: Template = { id: "", name: "", fields: [] as FieldDef[], defect_classes: [], interval_days: null };
  const [t, setT] = useState(blank);
  const [classes, setClasses] = useState("");
  const { busy, note, run } = useAction();
  const url = `/projects/${project.id}/inspection-templates`;
  const choose = (x: Template) => (setT(x), setClasses(x.defect_classes.join(", ")));
  return (
    <Dialog title="Inspection templates" open onClose={onClose} wide>
      <div className="grid gap-4 md:grid-cols-[14rem_1fr]">
        <ul className="space-y-1">
          {list.map((x) => (
            <li key={x.id}>
              <Button variant="quiet" className="w-full !justify-start" onClick={() => choose(x)}>
                {x.name}
              </Button>
            </li>
          ))}
          <li>
            <Button onClick={() => choose(blank)}>
              <Plus size={14} /> New template
            </Button>
          </li>
        </ul>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              const { id, ...body } = t;
              choose(await api<Template>(id ? `${url}/${id}` : url, { method: id ? "PUT" : "POST", json: { ...body, defect_classes: classes.split(",").map((s) => s.trim()).filter(Boolean) } }));
              await refresh("inspection-templates");
            }, "Template saved");
          }}
        >
          <div className="grid grid-cols-[1fr_10rem] gap-3">
            <Field label="Name">
              <Input required value={t.name} onChange={(e) => setT({ ...t, name: e.target.value })} />
            </Field>
            <Field label="Repeat after (days)">
              <Input type="number" min="1" value={t.interval_days ?? ""} onChange={(e) => setT({ ...t, interval_days: e.target.value ? Number(e.target.value) : null })} />
            </Field>
          </div>
          <Field label="Defect classes, separated by commas">
            <Input value={classes} onChange={(e) => setClasses(e.target.value)} />
          </Field>
          <FieldEditor fields={t.fields} onChange={(fields) => setT({ ...t, fields })} />
          {note}
          <div className="flex justify-end">
            <Button variant="primary" type="submit" disabled={busy}>
              Save template
            </Button>
          </div>
        </form>
      </div>
    </Dialog>
  );
}
