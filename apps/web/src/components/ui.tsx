"use client";

import * as RadixDialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { type ButtonHTMLAttributes, cloneElement, type InputHTMLAttributes, type ReactElement, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes, useId, useState } from "react";
import { errorText } from "@/lib/api";
import { CONDITION_COLOR } from "@/lib/geo";
import { useStore } from "@/lib/store";
import type { FieldDef } from "@/lib/types";

const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(" ");
const FIELD = "w-full rounded border border-line bg-white px-2 py-1.5 text-sm disabled:bg-sunk disabled:text-soft";

export function Button({ variant = "plain", className, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "plain" | "primary" | "danger" | "quiet" }) {
  return (
    <button
      type="button"
      {...p}
      className={cx(
        "inline-flex items-center justify-center gap-1.5 rounded px-2.5 py-1.5 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50",
        variant === "primary" && "bg-brand text-white hover:bg-brand-dark",
        variant === "plain" && "border border-line bg-white hover:bg-sunk",
        variant === "danger" && "border border-bad/40 bg-white text-bad hover:bg-bad/5",
        variant === "quiet" && "hover:bg-sunk",
        className,
      )}
    />
  );
}

export function IconButton({ label, active, className, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string; active?: boolean }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={active}
      {...p}
      className={cx("inline-grid size-8 shrink-0 place-items-center rounded disabled:opacity-40", active ? "bg-brand text-white" : "hover:bg-sunk", className)}
    />
  );
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactElement<{ id?: string; "aria-describedby"?: string }> }) {
  const id = useId();
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-xs font-medium text-soft">
        {label}
      </label>
      {cloneElement(children, { id, "aria-describedby": hint ? `${id}-h` : undefined })}
      {hint && (
        <p id={`${id}-h`} className="text-xs text-soft">
          {hint}
        </p>
      )}
    </div>
  );
}

export const Input = (p: InputHTMLAttributes<HTMLInputElement>) => <input {...p} className={cx(FIELD, p.className)} />;
export const TextArea = (p: TextareaHTMLAttributes<HTMLTextAreaElement>) => <textarea rows={3} {...p} className={cx(FIELD, p.className)} />;
export const Select = (p: SelectHTMLAttributes<HTMLSelectElement>) => <select {...p} className={cx(FIELD, p.className)} />;
export const Check = ({ label, ...p }: InputHTMLAttributes<HTMLInputElement> & { label: ReactNode }) => (
  <label className="flex items-center gap-2 text-sm">
    <input type="checkbox" {...p} className="size-4 accent-brand" />
    {label}
  </label>
);

export function Dialog({ title, open, onClose, wide, children }: { title: string; open: boolean; onClose: () => void; wide?: boolean; children: ReactNode }) {
  return (
    <RadixDialog.Root open={open} onOpenChange={(o) => !o && onClose()}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="fixed inset-0 z-40 bg-ink/40" />
        <RadixDialog.Content
          aria-describedby={undefined}
          className={cx("fixed left-1/2 top-1/2 z-50 flex max-h-[92vh] w-[calc(100vw-2rem)] -translate-x-1/2 -translate-y-1/2 flex-col rounded-md bg-white shadow-xl", wide ? "max-w-5xl" : "max-w-lg")}
        >
          <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
            <RadixDialog.Title className="font-semibold">{title}</RadixDialog.Title>
            <RadixDialog.Close asChild>
              <IconButton label="Close">
                <X size={16} />
              </IconButton>
            </RadixDialog.Close>
          </div>
          <div className="overflow-y-auto p-4">{children}</div>
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}

export const Note = ({ kind = "info", children }: { kind?: "info" | "warn" | "error"; children: ReactNode }) => (
  <div
    role={kind === "error" ? "alert" : undefined}
    className={cx("rounded border px-2.5 py-2 text-sm", kind === "error" ? "border-bad/40 bg-bad/5 text-bad" : kind === "warn" ? "border-[#e2c27a] bg-[#fdf6e3] text-warn" : "border-line bg-sunk")}
  >
    {children}
  </div>
);

export const Empty = ({ children }: { children: ReactNode }) => <p className="px-3 py-6 text-center text-sm text-soft">{children}</p>;

export function Section({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="border-b border-line px-3 py-3">
      <div className="mb-2 flex min-h-6 items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        {action}
      </div>
      {children}
    </section>
  );
}

export function Rows({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[minmax(6rem,auto)_1fr] gap-x-3 gap-y-1 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-soft">{k}</dt>
          <dd className="min-w-0 break-words tabular-nums">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export const Dot = ({ color }: { color: string }) => <span aria-hidden className="inline-block size-2.5 shrink-0 rounded-full" style={{ background: color }} />;
export const ConditionLabel = ({ value }: { value: string }) => (
  <span className="inline-flex items-center gap-1.5 capitalize">
    <Dot color={CONDITION_COLOR[value] ?? "#8b949b"} />
    {value}
  </span>
);

/** Runs an async action, blocks repeats, and shows what went wrong next to the control. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (f: () => Promise<unknown>, done?: string): Promise<boolean> => {
    setBusy(true);
    setError(null);
    try {
      await f();
      if (done) useStore.getState().notify(done);
      return true;
    } catch (e) {
      setError(errorText(e));
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run, note: error ? <Note kind="error">{error}</Note> : null };
}

/** Inputs for user-defined attributes and inspection questions. */
export function CustomFields({ fields, values, onChange }: { fields: FieldDef[]; values: Record<string, unknown>; onChange: (v: Record<string, unknown>) => void }) {
  const set = (k: string, v: unknown) => {
    const next = { ...values };
    if (v === "" || v === undefined || Number.isNaN(v)) delete next[k];
    else next[k] = v;
    onChange(next);
  };
  return fields.map((f) => {
    const label = `${f.label}${f.unit ? ` (${f.unit})` : ""}${f.required ? " *" : ""}`;
    const v = values[f.key];
    return (
      <Field key={f.key} label={label}>
        {f.type === "choice" || f.type === "boolean" ? (
          <Select value={v === undefined ? "" : String(v)} onChange={(e) => set(f.key, f.type === "boolean" && e.target.value ? e.target.value === "true" : e.target.value)}>
            <option value="">Not set</option>
            {(f.type === "boolean" ? ["true", "false"] : (f.options ?? [])).map((o) => (
              <option key={o} value={o}>
                {f.type === "boolean" ? (o === "true" ? "Yes" : "No") : o}
              </option>
            ))}
          </Select>
        ) : (
          <Input
            type={f.type === "number" ? "number" : f.type === "date" ? "date" : "text"}
            step="any"
            min={f.min ?? undefined}
            max={f.max ?? undefined}
            value={v === undefined ? "" : String(v)}
            onChange={(e) => set(f.key, f.type === "number" && e.target.value !== "" ? Number(e.target.value) : e.target.value)}
          />
        )}
      </Field>
    );
  });
}

/** Editor for the field definitions of asset types and inspection templates. */
export function FieldEditor({ fields, onChange }: { fields: FieldDef[]; onChange: (f: FieldDef[]) => void }) {
  const patch = (i: number, p: Partial<FieldDef>) => onChange(fields.map((f, k) => (k === i ? { ...f, ...p } : f)));
  return (
    <fieldset className="space-y-2">
      <legend className="text-xs font-medium text-soft">Fields</legend>
      {fields.map((f, i) => (
        <div key={i} className="grid grid-cols-[1fr_7rem_5rem_auto_auto] items-center gap-1.5">
          <Input
            aria-label={`Name of field ${i + 1}`}
            value={f.label}
            placeholder="Name"
            onChange={(e) => patch(i, { label: e.target.value, key: e.target.value.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || `field_${i + 1}` })}
          />
          <Select aria-label={`Type of field ${i + 1}`} value={f.type} onChange={(e) => patch(i, { type: e.target.value as FieldDef["type"] })}>
            {["text", "number", "boolean", "date", "choice"].map((t) => (
              <option key={t} value={t}>
                {t === "boolean" ? "yes/no" : t}
              </option>
            ))}
          </Select>
          <Input aria-label={`Unit of field ${i + 1}`} placeholder="Unit" value={f.unit ?? ""} onChange={(e) => patch(i, { unit: e.target.value || null })} />
          <Check label="Required" checked={!!f.required} onChange={(e) => patch(i, { required: e.target.checked })} />
          <IconButton label={`Remove field ${i + 1}`} onClick={() => onChange(fields.filter((_, k) => k !== i))}>
            <X size={14} />
          </IconButton>
          {f.type === "choice" && (
            <Input className="col-span-5" aria-label={`Options of field ${i + 1}`} placeholder="Options, separated by commas" defaultValue={f.options?.join(", ")} onBlur={(e) => patch(i, { options: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })} />
          )}
        </div>
      ))}
      <Button onClick={() => onChange([...fields, { key: `field_${fields.length + 1}`, label: "", type: "text" }])}>Add field</Button>
    </fieldset>
  );
}
