"use client";

import Link from "next/link";
import { useAgentName } from "@/lib/api";
import { words } from "@/lib/format";
import type { Task } from "@/lib/types";

const COLUMNS = ["backlog", "pending", "assigned", "in_progress", "under_review", "testing", "blocked", "completed"];

export function Board({ tasks, showProject = false }: { tasks: Task[]; showProject?: boolean }) {
  const name = useAgentName();
  const sorted = [...tasks].sort((a, b) => a.project_name.localeCompare(b.project_name) || a.key.localeCompare(b.key));
  // Empty columns stay visible but narrow, so that the board usually fits the screen.
  const widths = COLUMNS.map((c) => (tasks.some((t) => t.status === c) ? "minmax(10.5rem, 1fr)" : "5.25rem")).join(" ");
  return (
    <div className="-mx-4 overflow-x-auto px-4 pb-2 sm:-mx-8 sm:px-8">
      <div className="grid min-w-max gap-2" style={{ gridTemplateColumns: widths }}>
        {COLUMNS.map((column) => {
          const items = sorted.filter((t) => t.status === column);
          return (
            <section key={column} aria-label={words(column)} className="min-w-0">
              <h3 className="mb-2 flex justify-between px-1 text-xs font-medium text-soft"><span>{words(column)}</span><span>{items.length}</span></h3>
              <div className="min-h-24 space-y-2 rounded-lg bg-ink/[0.035] p-1.5">
                {items.map((task) => (
                  <Link key={task.id} href={`/tasks/${task.id}`} className="block rounded-md border border-line bg-card p-2.5 hover:border-soft">
                    <span className="block text-xs text-soft"><span className="font-mono">{task.key}</span>{showProject && ` ${task.project_name}`}</span>
                    <span className="block font-medium leading-snug">{task.title}</span>
                    <span className="mt-1 block text-xs text-soft">{name(task.active_agent ?? task.agent_key)}{task.attempt > 1 && `, attempt ${task.attempt}`}</span>
                    {(task.paused || task.blocked_reason) && <span className="mt-1 block text-xs text-warn">{task.paused ? "Paused by you" : words(task.blocked_reason ?? "")}</span>}
                  </Link>
                ))}
              </div>
            </section>
          );
        })}
      </div>
    </div>
  );
}
