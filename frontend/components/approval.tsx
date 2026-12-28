"use client";

import Link from "next/link";
import { useState } from "react";
import { useSWRConfig } from "swr";
import { api, useAgentName } from "@/lib/api";
import { when, words } from "@/lib/format";
import type { Approval, PlannedTask } from "@/lib/types";
import { Badge, Button, Code, field, Problem, useAction } from "./ui";

const LABELS: Record<string, { yes: string; no: string; change?: string; comment: string }> = {
  plan: { yes: "Approve plan", no: "Reject project", change: "Ask for changes", comment: "What should change?" },
  signoff: { yes: "Accept and merge", no: "Reject result", change: "Ask for changes", comment: "What should change?" },
  action: { yes: "Allow", no: "Refuse", comment: "Comment for the agent (optional)" },
  clarification: { yes: "Send answers", no: "Let the team decide", comment: "Your answers" },
  escalation: { yes: "Approve", no: "Reject", comment: "Advice for the agent (optional)" },
  budget: { yes: "Raise the limit", no: "Keep it and pause", comment: "Comment (optional)" },
};

export function ApprovalCard({ approval, showProject = true }: { approval: Approval; showProject?: boolean }) {
  const name = useAgentName();
  const { mutate } = useSWRConfig();
  const [comment, setComment] = useState("");
  const { busy, error, run } = useAction();
  const labels = LABELS[approval.kind] ?? LABELS.action;
  const decide = (decision: string) =>
    run(async () => {
      await api(`/approvals/${approval.id}/decision`, { method: "POST", body: { decision, comment, action_hash: approval.action_hash } });
      await mutate((key) => typeof key === "string");
    });
  const needsWords = approval.kind === "clarification";
  return (
    <article className="space-y-3 rounded-lg border border-warn/50 bg-card p-4" aria-label={approval.title}>
      <div>
        <p className="text-xs text-soft">
          {words(approval.kind)} from {name(approval.requested_by)}, {when(approval.created_at)}
          {showProject && <>, in <Link className="underline" href={`/projects/${approval.project_id}`}>{approval.project_name}</Link></>}
          {approval.task_id && <>, <Link className="underline" href={`/tasks/${approval.task_id}`}>open the task</Link></>}
        </p>
        <h3 className="mt-1 font-semibold">{approval.title}</h3>
      </div>
      <p className="max-h-72 overflow-auto whitespace-pre-wrap break-words">{approval.explanation}</p>
      {approval.action.plan && <PlanView tasks={approval.action.plan.tasks} />}
      {approval.action.tool && (
        <details>
          <summary className="cursor-pointer text-soft">Show the exact action</summary>
          <div className="mt-2"><Code>{`${approval.action.tool}\n${JSON.stringify(approval.action.arguments, null, 2)}`}</Code></div>
        </details>
      )}
      <textarea aria-label={labels.comment} placeholder={labels.comment} rows={needsWords ? 4 : 2} className={field} value={comment} onChange={(e) => setComment(e.target.value)} />
      <Problem error={error} />
      <div className="flex flex-wrap gap-2">
        <Button tone="main" disabled={busy || (needsWords && !comment.trim())} onClick={() => decide("approved")}>{labels.yes}</Button>
        {labels.change && <Button disabled={busy || !comment.trim()} title={comment.trim() ? undefined : "Write what should change first"} onClick={() => decide("changes_requested")}>{labels.change}</Button>}
        <Button tone={needsWords ? "plain" : "danger"} disabled={busy} onClick={() => decide("rejected")}>{labels.no}</Button>
      </div>
    </article>
  );
}

export function PlanView({ tasks }: { tasks: PlannedTask[] }) {
  const name = useAgentName();
  return (
    <ol className="divide-y divide-line rounded-md border border-line">
      {tasks.map((task) => (
        <li key={task.key}>
          <details className="px-3 py-2">
            <summary className="flex cursor-pointer flex-wrap items-baseline gap-x-2">
              <span className="font-mono text-xs text-soft">{task.key}</span>
              <span className="font-medium">{task.title}</span>
              <span className="text-soft">{name(task.agent)}{task.depends_on.length > 0 && `, after ${task.depends_on.join(" and ")}`}</span>
            </summary>
            <div className="mt-2 space-y-2 pb-1">
              <p className="whitespace-pre-wrap">{task.description}</p>
              <p className="text-soft">Files: {task.expected_outputs.join(", ")}</p>
              <Criteria items={task.acceptance_criteria} />
            </div>
          </details>
        </li>
      ))}
    </ol>
  );
}

export function Criteria({ items }: { items: PlannedTask["acceptance_criteria"] }) {
  if (!items.length) return null;
  return (
    <ul className="space-y-1">
      {items.map((c) => (
        <li key={c.id} className="flex gap-2">
          <span className="shrink-0 font-mono text-xs leading-6 text-soft">{c.id}</span>
          <span>{c.text} <span className="text-soft">({c.check === "judgement" ? "judged in review" : `checked by ${words(c.check).toLowerCase()}`})</span></span>
        </li>
      ))}
    </ul>
  );
}

export function PastDecision({ approval }: { approval: Approval }) {
  return (
    <li className="flex flex-wrap items-baseline justify-between gap-2 py-2">
      <span>{approval.title}{approval.comment && <span className="block text-soft">“{approval.comment}”</span>}</span>
      <span className="flex items-baseline gap-3"><Badge value={approval.status} /><span className="text-xs text-soft">{when(approval.decided_at)}</span></span>
    </li>
  );
}
