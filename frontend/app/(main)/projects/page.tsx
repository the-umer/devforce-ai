"use client";

import Link from "next/link";
import { Badge, Empty, Loading, Page } from "@/components/ui";
import { useApi } from "@/lib/api";
import { money, when, WORKFLOWS } from "@/lib/format";
import type { Project } from "@/lib/types";

export default function ProjectsPage() {
  const projects = useApi<Project[]>("/projects");
  return (
    <Page title="Projects" actions={<Link href="/projects/new" className="rounded-md bg-accent px-3 py-1.5 font-medium text-accent-ink">New project</Link>}>
      <Loading of={projects} />
      {projects.data?.length === 0 && <Empty>No projects yet.</Empty>}
      <ul className="space-y-3">
        {projects.data?.map((p) => (
          <li key={p.id}>
            <Link href={`/projects/${p.id}`} className="block rounded-lg border border-line bg-card p-4 hover:border-soft">
              <span className="flex flex-wrap items-center justify-between gap-2"><span className="text-base font-semibold">{p.name}</span><Badge value={p.status} /></span>
              <span className="mt-1 line-clamp-2 text-soft">{p.request}</span>
              <span className="mt-2 block text-xs text-soft">
                {WORKFLOWS[p.workflow]}. {p.tasks_completed} of {p.tasks_total} tasks done. {money(p.cost_usd)} of {money(p.budget_usd)} spent. Started {when(p.created_at)}.
                {p.pending_approvals > 0 && <strong className="text-warn"> {p.pending_approvals} waiting for you.</strong>}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </Page>
  );
}
