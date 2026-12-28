"use client";

import { useAgentName } from "@/lib/api";
import { when } from "@/lib/format";
import type { Review } from "@/lib/types";
import { Badge, TaskLink } from "./ui";

export function ReviewCard({ review: r, showTask = true }: { review: Review; showTask?: boolean }) {
  const name = useAgentName();
  return (
    <article className="rounded-lg border border-line bg-card p-4">
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-semibold">{r.kind === "security" ? "Security review" : "Code review"}{showTask && <>: <TaskLink id={r.task_id}>{r.task_key} {r.task_title}</TaskLink></>}</h2>
        <Badge value={r.decision} />
      </header>
      <p className="text-xs text-soft">{name(r.reviewer)}, attempt {r.attempt}, {when(r.created_at)}{showTask && `, ${r.project_name}`}</p>
      <p className="mt-2 whitespace-pre-wrap">{r.summary}</p>
      {r.findings.length > 0 && (
        <ul className="mt-3 space-y-3">
          {r.findings.map((f, i) => (
            <li key={i} className="border-t border-line pt-3">
              <p className="flex flex-wrap items-baseline gap-2"><Badge value={f.severity} /><span className="font-medium">{f.title}</span><span className="font-mono text-xs text-soft">{f.file}:{f.line}</span></p>
              <p className="mt-1">{f.detail}</p>
              <p className="mt-1 text-soft">Suggestion: {f.suggestion}</p>
            </li>
          ))}
        </ul>
      )}
    </article>
  );
}
