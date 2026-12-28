"use client";

import { useRouter } from "next/navigation";
import type { FormEvent } from "react";
import { Button, field, Problem, useAction } from "@/components/ui";
import { api, useApi } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const { data, error: unreachable } = useApi<{ registration_open: boolean }>("/auth/status");
  const { busy, error, run } = useAction();
  const first = data?.registration_open ?? false;

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const body = Object.fromEntries(new FormData(event.currentTarget));
    void run(async () => {
      await api(first ? "/auth/register" : "/auth/login", { method: "POST", body });
      router.replace("/");
    });
  };

  return (
    <main className="grid min-h-dvh place-items-center p-6">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">DevForce AI</h1>
          <p className="mt-1 text-soft">{first ? "Create the owner account for this installation." : "Sign in to your engineering team."}</p>
        </div>
        {first && <Field label="Your name" name="display_name" autoComplete="name" />}
        <Field label="Email" name="email" type="email" autoComplete="email" />
        <Field label="Password" name="password" type="password" autoComplete={first ? "new-password" : "current-password"} minLength={first ? 10 : 1} hint={first ? "At least 10 characters" : undefined} />
        <Problem error={error ?? unreachable} />
        <Button type="submit" tone="main" className="w-full py-2" disabled={busy || !data}>{first ? "Create account" : "Sign in"}</Button>
      </form>
    </main>
  );
}

function Field({ label, hint, ...input }: { label: string; hint?: string; name: string; type?: string; autoComplete: string; minLength?: number }) {
  return (
    <label className="block">
      <span className="mb-1 block font-medium">{label}</span>
      <input className={field} required {...input} />
      {hint && <span className="mt-1 block text-xs text-soft">{hint}</span>}
    </label>
  );
}
