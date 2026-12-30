"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, Field, Input, useAction } from "@/components/ui";
import { api } from "@/lib/api";

export default function Login() {
  const [create, setCreate] = useState(false);
  const [f, setF] = useState({ email: "", password: "", name: "", organization: "" });
  const { busy, note, run } = useAction();
  const router = useRouter();
  const client = useQueryClient();
  const put = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return (
    <main className="grid min-h-full place-items-center p-4">
      <div className="w-full max-w-sm rounded-md border border-line bg-white p-6">
        <h1 className="text-xl font-semibold">GeoTwin 3D</h1>
        <p className="mb-5 mt-1 text-sm text-soft">{create ? "Create an account and an organization." : "Sign in to your workspace."}</p>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              await api(create ? "/auth/register" : "/auth/login", { json: create ? f : { email: f.email, password: f.password } });
              client.clear();
              router.push("/projects");
            });
          }}
        >
          {create && (
            <>
              <Field label="Your name">
                <Input required autoComplete="name" value={f.name} onChange={put("name")} />
              </Field>
              <Field label="Organization">
                <Input required autoComplete="organization" value={f.organization} onChange={put("organization")} />
              </Field>
            </>
          )}
          <Field label="Email">
            <Input required type="email" autoComplete="email" value={f.email} onChange={put("email")} />
          </Field>
          <Field label="Password" hint={create ? "At least 10 characters." : undefined}>
            <Input required type="password" minLength={create ? 10 : undefined} autoComplete={create ? "new-password" : "current-password"} value={f.password} onChange={put("password")} />
          </Field>
          {note}
          <Button type="submit" variant="primary" className="w-full" disabled={busy}>
            {create ? "Create account" : "Sign in"}
          </Button>
        </form>
        <Button variant="quiet" className="mt-3 w-full" onClick={() => setCreate(!create)}>
          {create ? "I already have an account" : "Create an account"}
        </Button>
      </div>
    </main>
  );
}
