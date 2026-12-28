"use client";

import { useState } from "react";
import { Badge, Button, Card, field, Loading, Page, Problem, TaskLink, useAction } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { duration, money } from "@/lib/format";
import type { Agent } from "@/lib/types";

export default function AgentsPage() {
  const agents = useApi<Agent[]>("/agents");
  return (
    <Page title="Agents" about="Twelve specialists. You can rename them and switch off tools. Their roles and limits stay the same.">
      <Loading of={agents} />
      <div className="grid gap-4 md:grid-cols-2">{agents.data?.map((a) => <AgentCard key={a.key} agent={a} onChange={() => agents.mutate()} />)}</div>
    </Page>
  );
}

function AgentCard({ agent: a, onChange }: { agent: Agent; onChange: () => void }) {
  const [name, setName] = useState<string | null>(null);
  const { busy, error, run } = useAction();
  const change = (body: unknown) => run(async () => { await api(`/agents/${a.key}`, { method: "PATCH", body }); setName(null); onChange(); });
  return (
    <Card title={name === null ? a.display_name : <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void change({ display_name: name }); }}><input aria-label="Name" className={field} value={name} maxLength={80} required onChange={(e) => setName(e.target.value)} /><Button type="submit" disabled={busy}>Save</Button></form>}
      actions={name === null && <button type="button" className="text-soft hover:text-ink" onClick={() => setName(a.display_name)}>Rename</button>}>
      <div className="space-y-3">
        <p>{a.display_name !== a.role && <span className="block text-soft">{a.role}</span>}{a.description}</p>
        {a.working_on.length > 0 ? a.working_on.map((w) => <p key={w.task_id}><Badge value="in_progress" label="Working on" /> <TaskLink id={w.task_id}>{w.key} {w.title}</TaskLink> <span className="text-soft">in {w.project}</span></p>) : <p className="text-soft">Not working at the moment.</p>}
        <p className="text-xs text-soft">{a.completed_assignments} {a.completed_assignments === 1 ? "assignment" : "assignments"} completed{a.average_seconds !== null && `, ${duration(a.average_seconds)} on average`}. {money(a.cost_usd)} spent. Model: {a.model.split(":")[1]}.</p>
        <Problem error={error} />
        <details><summary className="cursor-pointer text-soft">Tools and permissions</summary>
          <ul className="mt-2 space-y-1">{a.tools.map((t) => <li key={t.name}><label className="flex items-center gap-2"><input type="checkbox" className="accent-accent" checked={t.allowed} disabled={busy} onChange={(e) => change({ tools: { [t.name]: e.target.checked } })} /><span className="font-mono text-xs">{t.name}</span></label></li>)}</ul>
          <p className="mt-2 text-xs text-soft">{a.write_paths.length ? `May write: ${a.write_paths.join(", ")}` : "May not write files."}</p>
        </details>
      </div>
    </Card>
  );
}
