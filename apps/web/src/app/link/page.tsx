"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, useSyncExternalStore } from "react";
import { Button, Empty, Field, Input, Note, useAction } from "@/components/ui";
import { api, errorText } from "@/lib/api";

interface Info {
  kind: "invitation" | "password";
  email: string;
  name: string;
  organization: string;
}
const watch = (f: () => void) => {
  window.addEventListener("hashchange", f);
  return () => window.removeEventListener("hashchange", f);
};

/** Opens an invitation or a link for a new password. The secret is behind the #, so no server logs it. */
export default function OpenLink() {
  const token = useSyncExternalStore(watch, () => location.hash.slice(1), () => null);
  const info = useQuery({ queryKey: ["link", token], queryFn: () => api<Info>("/auth/link", { json: { token } }), enabled: !!token, retry: false, staleTime: Infinity });
  const [password, setPassword] = useState("");
  const { busy, note, run } = useAction();
  const router = useRouter();
  const client = useQueryClient();
  const i = info.data;
  return (
    <main className="grid min-h-full place-items-center p-4">
      <div className="w-full max-w-sm rounded-md border border-line bg-white p-6">
        <h1 className="mb-3 text-xl font-semibold">{i?.kind === "invitation" ? `Join ${i.organization}` : "GeoTwin 3D"}</h1>
        {token === "" || info.error ? (
          <div className="space-y-3">
            <Note kind="error">{info.error ? errorText(info.error) : "This link is incomplete. Copy the whole address."}</Note>
            <Link className="text-sm text-brand underline" href="/login">
              Go to sign-in
            </Link>
          </div>
        ) : !i ? (
          <Empty>Checking the link…</Empty>
        ) : (
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              void run(async () => {
                await api("/auth/link/use", { json: { token, password } });
                // What an earlier account left behind. The used link stays, or it would be checked again.
                client.removeQueries({ predicate: (q) => q.queryKey[0] !== "link" });
                router.replace("/projects");
              });
            }}
          >
            <p className="text-sm text-soft">
              {i.kind === "invitation" ? "Choose a password for your new account" : "Choose a new password for"} <b className="text-ink">{i.email}</b>.
            </p>
            <input type="hidden" autoComplete="username" value={i.email} readOnly />
            <Field label="Password" hint="At least 10 characters.">
              <Input required type="password" minLength={10} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </Field>
            {note}
            <Button type="submit" variant="primary" className="w-full" disabled={busy}>
              {i.kind === "invitation" ? "Create account" : "Save password"}
            </Button>
          </form>
        )}
      </div>
    </main>
  );
}
