"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";
import { Button, field, Page, Problem, useAction } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import type { ProjectDetail, System, User } from "@/lib/types";

const KINDS = [
  ["new_app", "Build a new application", "From an empty folder to a tested project."],
  ["modify_repo", "Change existing code", "Add or change something in a repository you have."],
  ["debug", "Fix a bug", "Reproduce it, find the cause, fix it, and prevent it from returning."],
] as const;
const HINTS: Record<string, string> = {
  new_app: "What should the application do? Who uses it? What must it never do?",
  modify_repo: "What should be different afterwards?",
  debug: "What happens, what should happen instead, and how can it be triggered? Paste error messages here.",
};

export default function NewProjectPage() {
  const router = useRouter();
  const [workflow, setWorkflow] = useState("new_app");
  const [origin, setOrigin] = useState("folder");
  const { busy, error, run } = useAction();
  const { data: user } = useApi<User>("/auth/me");
  const { data: system } = useApi<System>("/system");
  const { data: folders } = useApi<string[]>(workflow === "new_app" ? null : "/projects/import-folders");
  const missingKey = system && !system.scripted && Object.values(system.models).some((m) => !{ anthropic: system.anthropic_key, openai: system.openai_key, google: system.google_key, openrouter: system.openrouter_key, nvidia: system.nvidia_key }[m.split(":")[0]]);

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (key: string) => String(form.get(key) ?? "").trim();
    void run(async () => {
      const source = workflow === "new_app" ? null
        : origin === "github" ? { type: "github", full_name: text("full_name").replace(/^https:\/\/github\.com\//, "").replace(/(\.git)?\/?$/, ""), branch: text("branch") }
        : { type: "folder", path: text("path") };
      const project = await api<ProjectDetail>("/projects", {
        method: "POST",
        body: { name: text("name"), request: text("request"), workflow, source, budget_usd: Number(text("budget")), require_plan_approval: form.get("approval") === "on" },
      });
      router.push(`/projects/${project.id}`);
    });
  };

  if (!user) return null;
  return (
    <Page title="New project" about="Describe what you want. The Manager Agent plans it and shows you the plan before any code is written.">
      {system?.scripted && <p className="rounded-md border border-warn/50 px-3 py-2 text-warn">Demonstration mode: agents replay a prepared script and do not follow your description. Set a model key and remove SCRIPTED_SCENARIO for real work.</p>}
      {missingKey && <Problem error="The key for your model provider is not set. Add it to the .env file and restart, otherwise the project pauses at its first step." />}
      <form onSubmit={submit} className="max-w-2xl space-y-5">
        <fieldset className="grid gap-2 sm:grid-cols-3">
          <legend className="mb-1 font-medium">What do you need?</legend>
          {KINDS.map(([key, title, about]) => (
            <label key={key} className={`cursor-pointer rounded-lg border bg-card p-3 has-focus-visible:outline-2 ${workflow === key ? "border-accent ring-1 ring-accent" : "border-line"}`}>
              <input type="radio" name="workflow" value={key} checked={workflow === key} onChange={() => setWorkflow(key)} className="sr-only" />
              <span className="block font-medium">{title}</span>
              <span className="text-xs text-soft">{about}</span>
            </label>
          ))}
        </fieldset>
        <label className="block"><span className="mb-1 block font-medium">Name</span><input name="name" required maxLength={160} className={field} /></label>
        {workflow !== "new_app" && (
          <div className="space-y-3">
            <label className="block"><span className="mb-1 block font-medium">Where is the code?</span>
              <select className={field} value={origin} onChange={(e) => setOrigin(e.target.value)}><option value="folder">In the import folder</option><option value="github">On GitHub</option></select>
            </label>
            {origin === "folder" ? (
              <label className="block"><span className="mb-1 block font-medium">Folder</span>
                <select name="path" required className={field}>{folders?.map((f) => <option key={f}>{f}</option>)}</select>
                <span className="mt-1 block text-xs text-soft">{folders?.length === 0 ? "The import folder is empty. Copy your project into it first." : "The team works on a copy. Your folder is not changed."}</span>
              </label>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block"><span className="mb-1 block font-medium">Repository</span><input name="full_name" required placeholder="owner/name" className={field} /></label>
                <label className="block"><span className="mb-1 block font-medium">Branch</span><input name="branch" placeholder="Default branch" className={field} /></label>
              </div>
            )}
          </div>
        )}
        <label className="block"><span className="mb-1 block font-medium">{workflow === "debug" ? "Describe the bug" : "Describe what you want"}</span>
          <textarea name="request" required minLength={10} rows={9} placeholder={HINTS[workflow]} className={field} />
        </label>
        <label className="block max-w-48"><span className="mb-1 block font-medium">Spending limit in dollars</span>
          <input name="budget" type="number" min="0.5" step="0.5" required defaultValue={user.settings.default_budget_usd ?? system?.limits.project_budget_usd ?? 10} className={field} />
          <span className="mt-1 block text-xs text-soft">The project stops and asks before it goes over.</span>
        </label>
        {workflow !== "debug" && (
          <label className="flex items-center gap-2"><input type="checkbox" name="approval" defaultChecked={user.settings.default_require_plan_approval ?? true} className="size-4 accent-accent" /> Show me the plan before agents write code</label>
        )}
        <Problem error={error} />
        <Button type="submit" tone="main" disabled={busy}>{busy ? "Starting" : "Start project"}</Button>
      </form>
    </Page>
  );
}
