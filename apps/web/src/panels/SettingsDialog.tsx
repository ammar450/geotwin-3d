"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, Check, Dialog, Field, Input, Note, Section, Select, TextArea, useAction } from "@/components/ui";
import { api, ApiError, errorText } from "@/lib/api";
import { moment, title } from "@/lib/format";
import { useP, useProject } from "@/lib/queries";
import { useStore } from "@/lib/store";
import { can, type Person, type Project, ROLES } from "@/lib/types";
import { CrsInput } from "./GeorefDialog";
import { AccessKeys, CopyText } from "./AccessKeys";
import { ConfirmButton } from "./LayersPanel";

export function SettingsDialog({ onClose }: { onClose: () => void }) {
  const p = useProject();
  const client = useQueryClient();
  const router = useRouter();
  const admin = can(p.role, "admin");
  const summary = useP<{ suggested_epsg: number | null }>("summary").data;
  const audit = useP<{ id: string; action: string; entity_type: string; user: string | null; at: string }[]>("audit?limit=30", { enabled: admin });
  const [f, setF] = useState({ name: p.name, description: p.description, crs: p.metric_epsg ? String(p.metric_epsg) : "", vertical_datum: p.vertical_datum, restricted: p.restricted });
  const { busy, note, run } = useAction();
  return (
    <Dialog title="Project settings" open onClose={onClose}>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            const { crs, ...rest } = f;
            const next = await api<Project>(`/projects/${p.id}`, { method: "PATCH", json: { ...rest, metric_epsg: crs ? Number(crs) : null } });
            client.setQueryData(["project", p.id], next);
            await client.invalidateQueries({ queryKey: ["p", p.id] });
            onClose();
          }, "Settings saved");
        }}
      >
        <fieldset disabled={!admin} className="space-y-3">
          <Field label="Name">
            <Input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
          </Field>
          <Field label="Description">
            <TextArea value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} />
          </Field>
          <Field label="Engineering coordinate system" hint="Projected and in metres. All distances, areas and volumes are calculated in it.">
            <CrsInput value={f.crs} onChange={(crs) => setF({ ...f, crs })} />
          </Field>
          {summary?.suggested_epsg && String(summary.suggested_epsg) !== f.crs && (
            <Button onClick={() => setF({ ...f, crs: String(summary.suggested_epsg) })}>Use EPSG:{summary.suggested_epsg}, which fits the data</Button>
          )}
          <Field label="Vertical datum">
            <Input value={f.vertical_datum} onChange={(e) => setF({ ...f, vertical_datum: e.target.value })} />
          </Field>
          <Check label="Only people with an explicit project role may open it" checked={f.restricted} onChange={(e) => setF({ ...f, restricted: e.target.checked })} />
        </fieldset>
        {!admin && <Note>Only administrators can change these settings.</Note>}
        {note}
        {admin && (
          <div className="flex justify-between">
            <ConfirmButton
              label="Delete project"
              question="Delete everything in it?"
              onConfirm={() =>
                run(async () => {
                  await api(`/projects/${p.id}`, { method: "DELETE" });
                  await client.invalidateQueries({ queryKey: ["projects"] });
                  router.push("/projects");
                })
              }
            />
            <Button type="submit" variant="primary" disabled={busy}>
              Save
            </Button>
          </div>
        )}
      </form>
      <AccessKeys />
      {admin && (
        <details className="mt-4 text-sm">
          <summary className="cursor-pointer font-medium">Latest changes</summary>
          <ul className="mt-2 space-y-1">
            {audit.data?.map((e) => (
              <li key={e.id}>
                <span className="text-soft">{moment(e.at)}</span> {e.user ?? "System"}: {title(e.action)} {title(e.entity_type).toLowerCase()}
              </li>
            ))}
          </ul>
        </details>
      )}
    </Dialog>
  );
}

export function MembersDialog({ org, onClose }: { org: string; onClose: () => void }) {
  const client = useQueryClient();
  const url = `/orgs/${org}/members`;
  const list = useQuery({ queryKey: ["members", org], queryFn: () => api<Person[]>(url) });
  const [f, setF] = useState({ email: "", name: "", role: "inspector" });
  const [link, setLink] = useState<{ text: string; url: string } | null>(null);
  const { busy, note, run } = useAction();
  const reload = () => client.invalidateQueries({ queryKey: ["members", org] });
  return (
    <Dialog title="Members" open onClose={onClose} wide>
      {list.error && <Note kind="error">{errorText(list.error)}</Note>}
      {note}
      <table className="w-full text-left text-sm">
        <tbody>
          {list.data?.map((m) => (
            <tr key={m.id} className="border-b border-line">
              <td className="py-2 font-medium">{m.name}</td>
              <td>{m.email}</td>
              <td className="w-36">
                <Select
                  aria-label={`Role of ${m.name}`}
                  value={m.role}
                  disabled={busy}
                  onChange={(e) =>
                    void run(async () => {
                      await api(`${url}/${m.id}`, { method: "PATCH", json: { role: e.target.value } });
                      await reload();
                    })
                  }
                >
                  {ROLES.map((r) => (
                    <option key={r} value={r}>
                      {title(r)}
                    </option>
                  ))}
                </Select>
              </td>
              <td className="whitespace-nowrap pl-3 text-right">
                <Button
                  variant="quiet"
                  disabled={busy}
                  onClick={() =>
                    void run(async () => {
                      setLink(null);
                      const { token } = await api<{ token: string }>(`${url}/${m.id}/password-link`, { method: "POST" });
                      setLink({ text: `Send this link to ${m.name} to choose a new password. It works once, for 24 hours.`, url: `${location.origin}/link#${token}` });
                    })
                  }
                >
                  New password
                </Button>
                <ConfirmButton
                  label="Remove"
                  question="Remove this member?"
                  onConfirm={() =>
                    run(async () => {
                      await api(`${url}/${m.id}`, { method: "DELETE" });
                      await reload();
                    })
                  }
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {link && (
        <div role="status" className="my-3 space-y-2 rounded-md border border-line p-3">
          <p className="text-sm">{link.text} Send it only to this person: whoever opens it first can use it.</p>
          <CopyText label="Link" value={link.url} />
        </div>
      )}
      <Section title="Add a member">
        <form
          className="grid grid-cols-2 items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              setLink(null);
              try {
                const { token } = await api<{ token: string }>(`/orgs/${org}/invitations`, { json: f });
                setLink({ text: `Send this link to ${f.name}. It works once, for 7 days.`, url: `${location.origin}/link#${token}` });
              } catch (e) {
                // Whoever has an account already needs no invitation.
                if (!(e instanceof ApiError && e.status === 409)) throw e;
                await api(url, { json: f });
                useStore.getState().notify("Member added");
                await reload();
              }
              setF({ email: "", name: "", role: "inspector" });
            });
          }}
        >
          <Field label="Name">
            <Input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
          </Field>
          <Field label="Email">
            <Input required type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} />
          </Field>
          <Field label="Role">
            <Select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>
              {ROLES.map((r) => (
                <option key={r} value={r}>
                  {title(r)}
                </option>
              ))}
            </Select>
          </Field>
          <Button type="submit" variant="primary" disabled={busy}>
            Add member
          </Button>
        </form>
      </Section>
    </Dialog>
  );
}

export function PasswordDialog({ onClose }: { onClose: () => void }) {
  const [f, setF] = useState({ current: "", password: "" });
  const [done, setDone] = useState(false);
  const { busy, note, run } = useAction();
  if (done)
    return (
      <Dialog title="Change password" open onClose={onClose}>
        <Note>Your password is changed. All other devices are signed out.</Note>
      </Dialog>
    );
  return (
    <Dialog title="Change password" open onClose={onClose}>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void run(() => api("/auth/password", { json: f })).then((ok) => ok && setDone(true));
        }}
      >
        <Field label="Current password">
          <Input required type="password" autoComplete="current-password" value={f.current} onChange={(e) => setF({ ...f, current: e.target.value })} />
        </Field>
        <Field label="New password" hint="At least 10 characters.">
          <Input required type="password" minLength={10} autoComplete="new-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} />
        </Field>
        {note}
        <div className="flex justify-end">
          <Button type="submit" variant="primary" disabled={busy}>
            Save password
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
