"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, Dialog, Empty, Field, Input, Note, Select, TextArea, useAction } from "@/components/ui";
import { MembersDialog, PasswordDialog } from "@/panels/SettingsDialog";
import { CrsInput } from "@/panels/GeorefDialog";
import { api, ApiError, errorText } from "@/lib/api";
import { title } from "@/lib/format";
import { useMe } from "@/lib/queries";
import { can, type Project } from "@/lib/types";

export default function Projects() {
  const me = useMe();
  const router = useRouter();
  const client = useQueryClient();
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Project[]>("/projects"), enabled: me.isSuccess });
  const [creating, setCreating] = useState(false);
  const [password, setPassword] = useState(false);
  const [org, setOrg] = useState<string | null>(null);
  const signedOut = me.error instanceof ApiError && me.error.status === 401;
  useEffect(() => {
    if (signedOut) router.replace("/login");
  }, [signedOut, router]);
  const orgs = me.data?.organizations ?? [];
  const { busy, note, run } = useAction();
  const home = orgs.find((o) => can(o.role, "editor"));
  return (
    <main className="mx-auto max-w-4xl p-6">
      <header className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold">Projects</h1>
        <div className="flex items-center gap-2">
          {me.data && <span className="text-sm text-soft">{me.data.name}</span>}
          <Button variant="quiet" onClick={() => setPassword(true)}>
            Change password
          </Button>
          <Button
            onClick={async () => {
              await api("/auth/logout", { method: "POST" }).catch(() => null);
              client.clear();
              router.push("/login");
            }}
          >
            Sign out
          </Button>
          {home && (
            <Button
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  const p = await api<Project>("/projects/example", { json: { org_id: home!.id } });
                  await client.invalidateQueries({ queryKey: ["projects"] });
                  router.push(`/p/${p.id}`);
                })
              }
            >
              Add example
            </Button>
          )}
          {home && (
            <Button variant="primary" onClick={() => setCreating(true)}>
              New project
            </Button>
          )}
        </div>
      </header>
      {note}
      {(me.error || projects.error) && !signedOut && <Note kind="error">{errorText(me.error ?? projects.error)}</Note>}
      {projects.isSuccess && !projects.data.length && (
        <div className="rounded-md border border-line bg-white">
          <Empty>No projects yet. A project holds the data, assets and inspections of one undertaking.</Empty>
        </div>
      )}
      <ul className="divide-y divide-line overflow-hidden rounded-md border border-line bg-white empty:hidden">
        {projects.data?.map((p) => (
          <li key={p.id}>
            <Link href={`/p/${p.id}`} className="block px-4 py-3 hover:bg-sunk">
              <span className="font-medium">{p.name}</span>
              <span className="float-right text-sm text-soft">{title(p.role)}</span>
              <span className="block text-sm text-soft">{p.description || (p.metric_crs?.name ?? "No engineering coordinate system chosen")}</span>
            </Link>
          </li>
        ))}
      </ul>
      {orgs.some((o) => can(o.role, "admin")) && (
        <section className="mt-6">
          <h2 className="mb-2 text-sm font-semibold">Organizations</h2>
          {orgs.map((o) => (
            <div key={o.id} className="flex items-center justify-between py-1 text-sm">
              {o.name}
              {can(o.role, "admin") && <Button onClick={() => setOrg(o.id)}>Manage members</Button>}
            </div>
          ))}
        </section>
      )}
      {password && <PasswordDialog onClose={() => setPassword(false)} />}
      {org && <MembersDialog org={org} onClose={() => setOrg(null)} />}
      {creating && me.data && <NewProject orgs={orgs.filter((o) => can(o.role, "editor"))} onClose={() => setCreating(false)} />}
    </main>
  );
}

function NewProject({ orgs, onClose }: { orgs: { id: string; name: string }[]; onClose: () => void }) {
  const router = useRouter();
  const client = useQueryClient();
  const { busy, note, run } = useAction();
  const [f, setF] = useState({ org_id: orgs[0]!.id, name: "", description: "", crs: "", vertical_datum: "" });
  return (
    <Dialog title="New project" open onClose={onClose}>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            const { crs, vertical_datum, ...rest } = f;
            const p = await api<Project>("/projects", { json: { ...rest, metric_epsg: crs ? Number(crs.split("+")[0]) : null, vertical_datum: vertical_datum || "unknown" } });
            await client.invalidateQueries({ queryKey: ["projects"] });
            router.push(`/p/${p.id}`);
          });
        }}
      >
        <Field label="Name">
          <Input required autoFocus maxLength={200} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
        </Field>
        {orgs.length > 1 && (
          <Field label="Organization">
            <Select value={f.org_id} onChange={(e) => setF({ ...f, org_id: e.target.value })}>
              {orgs.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </Select>
          </Field>
        )}
        <Field label="Description">
          <TextArea value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} />
        </Field>
        <Field label="Engineering coordinate system" hint="Projected and in metres. Used for all measurements. You can choose it later, once data is on the map.">
          <CrsInput value={f.crs} onChange={(crs) => setF({ ...f, crs })} />
        </Field>
        <Field label="Vertical datum">
          <Input value={f.vertical_datum} placeholder="unknown" onChange={(e) => setF({ ...f, vertical_datum: e.target.value })} />
        </Field>
        {note}
        <div className="flex justify-end">
          <Button variant="primary" type="submit" disabled={busy}>
            Create project
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
