"use client";

import { useRouter } from "next/navigation";
import type { FormEvent } from "react";
import { useState } from "react";
import { Badge, Button, Card, field, Loading, Page, Problem, useAction } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { words } from "@/lib/format";
import type { System, User } from "@/lib/types";

export default function SettingsPage() {
  const router = useRouter();
  const user = useApi<User>("/auth/me", { revalidateOnFocus: false });
  const system = useApi<System>("/system");
  const { busy, error, run } = useAction();
  const [saved, setSaved] = useState(false);
  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setSaved(false);
    void run(async () => {
      await api("/auth/me", { method: "PATCH", body: { display_name: form.get("name"), default_budget_usd: Number(form.get("budget")), default_require_plan_approval: form.get("approval") === "on" } });
      await user.mutate();
      setSaved(true);
    });
  };
  const s = system.data;
  return (
    <Page title="Settings" actions={<Button onClick={() => run(async () => { await api("/auth/logout", { method: "POST" }); router.replace("/login"); })}>Sign out</Button>}>
      <Card title="Your preferences">
        {user.data && s && (
          <form onSubmit={save} className="max-w-md space-y-4">
            <label className="block"><span className="mb-1 block font-medium">Your name</span><input name="name" className={field} required defaultValue={user.data.display_name} /></label>
            <label className="block"><span className="mb-1 block font-medium">Spending limit for new projects, in dollars</span><input name="budget" type="number" min="0.5" step="0.5" required className={field} defaultValue={user.data.settings.default_budget_usd ?? s.limits.project_budget_usd} /></label>
            <label className="flex items-center gap-2"><input name="approval" type="checkbox" className="size-4 accent-accent" defaultChecked={user.data.settings.default_require_plan_approval ?? true} /> Show me the plan before agents write code</label>
            <Problem error={error} />
            <div className="flex items-center gap-3"><Button type="submit" tone="main" disabled={busy}>Save</Button>{saved && <span role="status" className="text-good">Saved</span>}</div>
          </form>
        )}
      </Card>
      <Card title="System">
        <Loading of={system} />
        {s && (
          <div className="grid gap-6 sm:grid-cols-2">
            <ul className="space-y-1.5">
              <State ok={s.sandbox} label="Sandbox for running agent code" off="Not reachable" />
              {([["anthropic", "Anthropic key", s.anthropic_key], ["google", "Google Gemini key", s.google_key], ["openrouter", "OpenRouter key", s.openrouter_key], ["nvidia", "NVIDIA key", s.nvidia_key], ["openai", "OpenAI key", s.openai_key]] as const).map(([provider, label, ok]) => {
                const used = !s.scripted && Object.values(s.models).some((m) => m.startsWith(`${provider}:`));
                return <State key={provider} ok={ok} label={used ? label : `${label} (optional)`} off="Not set" optional={!used} />;
              })}
              <State ok={s.github_token} label="GitHub token (optional)" off="Not set" optional />
              <State ok={s.vector_search} label="Vector search (optional)" off="Off, using text search" optional />
            </ul>
            <dl className="space-y-1.5">
              {s.scripted ? <p className="text-warn">Demonstration mode is on. No language model is used.</p> : Object.entries(s.models).map(([k, v]) => <div key={k} className="flex justify-between gap-3"><dt className="text-soft">{words(k)}</dt><dd className="font-mono text-xs">{v}</dd></div>)}
              {Object.entries(s.limits).map(([k, v]) => <div key={k} className="flex justify-between gap-3"><dt className="text-soft">{words(k)}</dt><dd>{v}</dd></div>)}
            </dl>
          </div>
        )}
        <p className="mt-4 text-xs text-soft">Keys, models and limits are set in the .env file, so that no secret passes through the browser.</p>
      </Card>
    </Page>
  );
}

function State({ ok, label, off, optional = false }: { ok: boolean; label: string; off: string; optional?: boolean }) {
  return <li className="flex justify-between gap-3"><span>{label}</span><Badge value={ok ? "passed" : optional ? "none" : "failed"} label={ok ? "Ready" : off} /></li>;
}
