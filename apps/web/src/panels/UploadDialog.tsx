"use client";

import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Button, Check, Dialog, Field, Input, Note, Select, useAction } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { bytes } from "@/lib/format";
import { useDatasets, useProject, useRefresh, useSurveys } from "@/lib/queries";
import { useStore } from "@/lib/store";
import { uploadFile } from "@/lib/upload";

interface Formats {
  supported: { key: string; label: string; extensions: string[]; note: string }[];
  unsupported: { extension: string; reason: string }[];
}

export function UploadDialog({ onClose }: { onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const surveys = useSurveys().data ?? [];
  const datasets = useDatasets().data ?? [];
  const formats = useQuery({ queryKey: ["formats"], queryFn: () => api<Formats>("/formats"), staleTime: Infinity }).data;
  const [file, setFile] = useState<File | null>(null);
  const [form, setForm] = useState({ name: "", survey_id: "", dataset_id: "", license: "", attribution: "", synthetic: false });
  const [progress, setProgress] = useState<number | null>(null);
  const [duplicate, setDuplicate] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const session = useRef<string | null>(null);
  const { busy, note, run } = useAction();

  const submit = (allow_duplicate = false) =>
    run(async () => {
      if (!file) return;
      abort.current = new AbortController();
      setDuplicate(false);
      try {
        if (!session.current) {
          setProgress(0);
          session.current = await uploadFile(project.id, file, setProgress, abort.current.signal);
        }
        await api(`/projects/${project.id}/uploads/${session.current}/complete`, {
          json: { ...form, name: form.name || null, survey_id: form.survey_id || null, dataset_id: form.dataset_id || null, allow_duplicate },
        });
      } catch (e) {
        if ((e as Error).name === "AbortError") throw new Error("Paused. Choose the same file again to continue.");
        if (e instanceof ApiError && (e.detail as { duplicate_of?: string } | null)?.duplicate_of) setDuplicate(true);
        throw e;
      } finally {
        setProgress(null);
      }
      await refresh("datasets", "layers", "jobs");
      useStore.getState().set({ panel: "jobs" });
      useStore.getState().notify("Uploaded. Processing has started.");
      onClose();
    });

  return (
    <Dialog title="Import data" open onClose={() => (busy ? abort.current?.abort() : onClose())}>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <Field label="File" hint={file ? bytes(file.size) : "Zip archives are accepted for shapefiles, OBJ with textures, 3D Tiles and photos."}>
          <Input
            type="file"
            required
            onChange={(e) => {
              setFile(e.target.files?.[0] ?? null);
              session.current = null;
              setDuplicate(false);
            }}
          />
        </Field>
        <Field label="Name">
          <Input value={form.name} placeholder={file?.name} maxLength={200} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Survey">
            <Select value={form.survey_id} onChange={(e) => setForm({ ...form, survey_id: e.target.value })}>
              <option value="">None</option>
              {surveys.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} ({s.captured_on})
                </option>
              ))}
            </Select>
          </Field>
          <Field label="New version of">
            <Select value={form.dataset_id} onChange={(e) => setForm({ ...form, dataset_id: e.target.value })}>
              <option value="">A new dataset</option>
              {datasets.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="License">
            <Input value={form.license} placeholder="e.g. CC BY 4.0" onChange={(e) => setForm({ ...form, license: e.target.value })} />
          </Field>
          <Field label="Attribution">
            <Input value={form.attribution} onChange={(e) => setForm({ ...form, attribution: e.target.value })} />
          </Field>
        </div>
        <Check label="Synthetic data, not a real measurement" checked={form.synthetic} onChange={(e) => setForm({ ...form, synthetic: e.target.checked })} />
        {progress !== null && (
          <div>
            <progress className="h-2 w-full accent-brand" value={progress} max={1} aria-label="Upload progress" />
            <p className="text-xs text-soft">{Math.round(progress * 100)} % uploaded</p>
          </div>
        )}
        {note}
        <div className="flex justify-end gap-2">
          {busy && <Button onClick={() => abort.current?.abort()}>Pause</Button>}
          {duplicate && <Button onClick={() => void submit(true)}>Import anyway</Button>}
          <Button variant="primary" type="submit" disabled={busy || !file}>
            {busy ? "Uploading…" : "Import"}
          </Button>
        </div>
      </form>
      <details className="mt-4 text-sm">
        <summary className="cursor-pointer font-medium">Supported formats</summary>
        <ul className="mt-2 space-y-1">
          {formats?.supported.map((f) => (
            <li key={f.key}>
              <span className="font-medium">{f.label}</span> <span className="text-soft">{f.extensions.join(", ")}</span>
              {f.note && <span className="block text-xs text-soft">{f.note}</span>}
            </li>
          ))}
        </ul>
        {!!formats?.unsupported?.length && (
          <Note>
            <span className="font-medium">Not supported:</span> {formats.unsupported.map((u) => `${u.extension} (${u.reason})`).join("; ")}
          </Note>
        )}
      </details>
    </Dialog>
  );
}
