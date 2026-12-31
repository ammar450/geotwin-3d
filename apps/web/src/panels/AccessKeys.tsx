"use client";

import { useState } from "react";
import { Button, Field, Input, Note, useAction } from "@/components/ui";
import { api } from "@/lib/api";
import { day } from "@/lib/format";
import { useP, useProject, useRefresh } from "@/lib/queries";
import { ConfirmButton } from "./LayersPanel";

interface AccessKey {
  id: string;
  name: string;
  person: string;
  expires_at: string;
  last_used_at: string | null;
}

/** Text that is shown once, with a button to copy it. */
export function CopyText({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Field label={label}>
      <span className="flex gap-2">
        <Input readOnly aria-label={label} value={value} onFocus={(e) => e.target.select()} />
        <Button onClick={() => void navigator.clipboard?.writeText(value).then(() => setCopied(true))}>{copied ? "Copied" : "Copy"}</Button>
      </span>
    </Field>
  );
}

/** Reading the project's layers from QGIS, ArcGIS or a script through OGC API Features. */
export function AccessKeys() {
  const p = useProject();
  const keys = useP<AccessKey[]>("access-keys").data ?? [];
  const refresh = useRefresh();
  const [name, setName] = useState("");
  const [fresh, setFresh] = useState<string | null>(null);
  const { busy, note, run } = useAction();
  return (
    <details className="mt-4 text-sm">
      <summary className="cursor-pointer font-medium">Connect QGIS or ArcGIS</summary>
      <div className="mt-2 space-y-3">
        <p className="text-soft">
          Assets, defects and imported vector layers can be read in any program that supports OGC API Features. Add a connection with this address and Basic sign-in. Any user name works, and the access key is the password.
        </p>
        <CopyText label="Address" value={`${location.origin}/api/ogc/${p.id}`} />
        <form
          className="flex items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              const k = await api<{ key: string }>(`/projects/${p.id}/access-keys`, { json: { name } });
              setFresh(k.key);
              setName("");
              await refresh("access-keys");
            });
          }}
        >
          <div className="grow">
            <Field label="Name of the new key">
              <Input required maxLength={100} placeholder="QGIS on my laptop" value={name} onChange={(e) => setName(e.target.value)} />
            </Field>
          </div>
          <Button type="submit" disabled={busy}>
            Create key
          </Button>
        </form>
        {note}
        {fresh && (
          <>
            <CopyText label="Access key" value={fresh} />
            <Note kind="warn">Copy it now. It is not shown again. It can read this project and change nothing.</Note>
          </>
        )}
        <ul>
          {keys.map((k) => (
            <li key={k.id} className="flex items-center justify-between border-t border-line py-1.5">
              <span>
                {k.name} <span className="text-soft">· {k.person} · valid until {day(k.expires_at)} · {k.last_used_at ? `used ${day(k.last_used_at)}` : "never used"}</span>
              </span>
              <ConfirmButton
                label="Delete"
                question="Delete this key?"
                onConfirm={() =>
                  run(async () => {
                    await api(`/projects/${p.id}/access-keys/${k.id}`, { method: "DELETE" });
                    await refresh("access-keys");
                  })
                }
              />
            </li>
          ))}
        </ul>
      </div>
    </details>
  );
}
