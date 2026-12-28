"use client";

import Link from "next/link";
import { ApprovalCard } from "@/components/approval";
import { EventList } from "@/components/events";
import { Badge, Card, Empty, Loading, Page } from "@/components/ui";
import { useAgentName, useApi } from "@/lib/api";
import { count, duration, money } from "@/lib/format";
import type { Agent, Approval, Event, Metrics, Project } from "@/lib/types";

export default function OverviewPage() {
  const metrics = useApi<Metrics>("/metrics");
  const approvals = useApi<Approval[]>("/approvals?status=pending");
  const projects = useApi<Project[]>("/projects");
  const agents = useApi<Agent[]>("/agents");
  const events = useApi<Event[]>("/activity?limit=12");
  const name = useAgentName();
  const m = metrics.data;
  const working = agents.data?.filter((a) => a.working_on.length > 0) ?? [];
  const active = projects.data?.filter((p) => !["completed", "failed", "cancelled"].includes(p.status)) ?? [];
  return (
    <Page title="Overview" actions={<NewProject />}>
      {!!approvals.data?.length && (
        <section className="space-y-3" aria-label="Waiting for you">
          <h2 className="font-semibold">Waiting for you</h2>
          {approvals.data.map((a) => <ApprovalCard key={a.id} approval={a} />)}
        </section>
      )}
      <Loading of={metrics} />
      {m && (
        <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-5">
          <Number label="Projects" value={m.projects_total} />
          <Number label="Active projects" value={m.projects_active} />
          <Number label="Completed projects" value={m.projects_completed} />
          <Number label="Failed tasks" value={m.tasks_failed} />
          <Number label="Pending approvals" value={m.pending_approvals} />
          <Number label="Agents working now" value={m.active_agents} />
          <Number label="Completed assignments" value={m.completed_assignments} />
          <Number label="Average task time" value={duration(m.average_task_seconds)} />
          <Number label="Model tokens" value={count(m.input_tokens + m.output_tokens)} />
          <Number label="Estimated model cost" value={money(m.cost_usd)} />
        </dl>
      )}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Active projects">
          {active.length ? (
            <ul className="divide-y divide-line">
              {active.map((p) => (
                <li key={p.id} className="flex items-center justify-between gap-3 py-2 first:pt-0 last:pb-0">
                  <Link href={`/projects/${p.id}`} className="min-w-0 truncate font-medium hover:underline">{p.name}</Link>
                  <span className="flex items-center gap-3"><span className="text-xs text-soft">{p.tasks_completed} of {p.tasks_total} tasks</span><Badge value={p.status} /></span>
                </li>
              ))}
            </ul>
          ) : <Empty>No active project. Describe an application, and the team starts planning it.</Empty>}
        </Card>
        <Card title="Agents working now">
          {working.length ? (
            <ul className="space-y-2">
              {working.map((a) => <li key={a.key}><span className="font-medium">{name(a.key)}</span> <span className="text-soft">{a.working_on.map((w) => `${w.key} ${w.title}`).join(", ")}</span></li>)}
            </ul>
          ) : <Empty>No agent is working at the moment.</Empty>}
        </Card>
      </div>
      <Card title="Latest activity" actions={<Link href="/activity" className="text-soft hover:text-ink">See all</Link>}>
        {events.data?.length ? <EventList events={events.data} /> : <Empty>Nothing has happened yet.</Empty>}
      </Card>
    </Page>
  );
}

const NewProject = () => <Link href="/projects/new" className="rounded-md bg-accent px-3 py-1.5 font-medium text-accent-ink hover:opacity-90">New project</Link>;

function Number({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="flex flex-col-reverse justify-end bg-card p-4">
      <dt className="text-xs text-soft">{label}</dt>
      <dd className="text-xl font-semibold tabular-nums">{value}</dd>
    </div>
  );
}
