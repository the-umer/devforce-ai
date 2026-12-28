"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { ApprovalCard, Criteria } from "@/components/approval";
import { MessageList } from "@/components/messages";
import { ReviewCard } from "@/components/review";
import { Badge, Button, Card, Code, Empty, field, Loading, Page, Problem, useAction } from "@/components/ui";
import { api, useAgentName, useApi } from "@/lib/api";
import { money, when, words } from "@/lib/format";
import type { Approval, Message, Review, Step, TaskDetail, TestReport } from "@/lib/types";

const DEVELOPERS = ["backend_developer", "frontend_developer", "database_engineer", "debugger"];

export default function TaskPage() {
  const { id } = useParams<{ id: string }>();
  const task = useApi<TaskDetail>(`/tasks/${id}`);
  const steps = useApi<Step[]>(`/tasks/${id}/steps?limit=500`);
  const reviews = useApi<Review[]>(`/reviews?task_id=${id}`);
  const tests = useApi<TestReport[]>(`/test-reports?task_id=${id}`);
  const messages = useApi<Message[]>(`/messages?task_id=${id}`);
  const t = task.data;
  const approvals = useApi<Approval[]>(t ? `/approvals?project_id=${t.project_id}&status=pending` : null);
  const name = useAgentName();
  if (!t) return <Page title="Task"><Loading of={task} /></Page>;
  return (
    <Page
      title={<><span className="mr-2 font-mono text-lg text-soft">{t.key}</span>{t.title}</>}
      about={<span className="flex flex-wrap items-center gap-x-3"><Badge value={t.outcome === "failed" || t.outcome === "cancelled" ? t.outcome : t.paused ? "paused" : t.status} /><Link href={`/projects/${t.project_id}`} className="underline">{t.project_name}</Link><span>{name(t.agent_key)}</span><span>Attempt {t.attempt} of {t.max_attempts}</span><span>{money(t.cost_usd)}</span></span>}
      actions={<Controls task={t} onChange={() => task.mutate()} />}
    >
      {t.blocked_reason && <p className="text-warn">{words(t.blocked_reason)}</p>}
      {approvals.data?.filter((a) => a.task_id === t.id).map((a) => <ApprovalCard key={a.id} approval={a} showProject={false} />)}
      <div className="grid gap-6 lg:grid-cols-[1fr_20rem]">
        <div className="min-w-0 space-y-6">
          <Card title="Assignment">
            <p className="whitespace-pre-wrap">{t.description}</p>
            {t.acceptance_criteria.length > 0 && <div className="mt-4"><h3 className="mb-1 font-medium">Acceptance criteria</h3><Criteria items={t.acceptance_criteria} /></div>}
          </Card>
          <Card title="Checks">
            {Object.keys(t.checks).length === 0 && <Empty>No check has run yet.</Empty>}
            {Object.entries(t.checks).map(([stage, result]) => (
              <div key={stage} className="mb-4 last:mb-0">
                <h3 className="mb-1 font-medium">{words(stage)}</h3>
                <ul className="space-y-1">
                  {result.checks.map((c, i) => (
                    <li key={i}>
                      <details><summary className={`flex items-baseline gap-2 ${c.detail ? "cursor-pointer" : "list-none"}`}><Badge value={c.passed ? "passed" : c.informational ? "minor" : "failed"} label={c.informational && !c.passed ? "Known before" : undefined} />{c.name}</summary>{c.detail && <Code>{c.detail}</Code>}</details>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </Card>
          {reviews.data?.map((r) => <ReviewCard key={r.id} review={r} showTask={false} />)}
          <Card title="What the agents did">
            {steps.data?.length ? <Steps steps={steps.data} /> : <Empty>No agent has started yet.</Empty>}
          </Card>
        </div>
        <aside className="space-y-6">
          <Card title="Details">
            <dl className="space-y-3">
              <Item label="Priority">{words(t.priority)}</Item>
              <Item label="Waits for">{t.dependencies.join(", ") || "Nothing"}</Item>
              {t.deadline && <Item label="Deadline">{when(t.deadline)}</Item>}
              <Item label="May write"><span className="font-mono text-xs break-words">{t.write_paths.join(", ")}</span></Item>
              {t.expected_outputs.length > 0 && <Item label="Expected files"><span className="font-mono text-xs break-words">{t.expected_outputs.join(", ")}</span></Item>}
              {t.started_at && <Item label="Started">{when(t.started_at)}</Item>}
              {t.completed_at && <Item label="Completed">{when(t.completed_at)}</Item>}
              {t.merged_commit && <Item label="Commit"><span className="font-mono text-xs">{t.merged_commit.slice(0, 10)}</span></Item>}
            </dl>
          </Card>
          <Card title="Test runs">
            {tests.data?.length ? <ul className="space-y-2">{tests.data.slice(0, 12).map((r) => <li key={r.id}><Badge value={r.state} /> <span className="text-xs text-soft">{r.suite}, attempt {r.attempt}, {r.passed} passed, {r.failed} failed</span></li>)}</ul> : <Empty>No tests executed.</Empty>}
          </Card>
          <Card title="Assignments">
            <ul className="space-y-2">{t.assignments.map((a, i) => <li key={i}>{name(a.agent_key)}<span className="block text-xs text-soft">Attempt {a.attempt}, {when(a.created_at)}{a.outcome && `, ${words(a.outcome).toLowerCase()}`}</span></li>)}</ul>
          </Card>
          <Card title="Messages">{messages.data?.length ? <MessageList messages={messages.data} compact /> : <Empty>None.</Empty>}</Card>
        </aside>
      </div>
    </Page>
  );
}

function Item({ label, children }: { label: string; children: React.ReactNode }) {
  return <div><dt className="text-xs text-soft">{label}</dt><dd>{children}</dd></div>;
}

function Controls({ task: t, onChange }: { task: TaskDetail; onChange: () => void }) {
  const { busy, error, run } = useAction();
  const [form, setForm] = useState<"" | "retry" | "reassign" | "cancel">("");
  const [text, setText] = useState("");
  const [agent, setAgent] = useState("");
  const name = useAgentName();
  const send = (action: string, body?: unknown) => run(async () => { await api(`/tasks/${t.id}/${action}`, { method: "POST", body }); setForm(""); onChange(); });
  if (t.status === "completed") return null;
  const givenUp = t.outcome !== null;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {givenUp ? <Button onClick={() => setForm("retry")}>Retry</Button> : (<>
          {t.paused ? <Button tone="main" disabled={busy} onClick={() => send("resume")}>Resume</Button> : <Button disabled={busy} onClick={() => send("pause")}>Pause</Button>}
          {DEVELOPERS.includes(t.agent_key) && <Button onClick={() => setForm("reassign")}>Reassign</Button>}
          <Button disabled={busy} onClick={() => run(async () => { await api(`/tasks/${t.id}`, { method: "PATCH", body: { requires_approval: !t.requires_approval } }); onChange(); })}>{t.requires_approval ? "Merge without asking me" : "Ask me before merging"}</Button>
          <Button tone="danger" onClick={() => setForm("cancel")}>Cancel task</Button>
        </>)}
      </div>
      {form === "retry" && <div className="space-y-2"><textarea className={field} rows={3} aria-label="Instructions" placeholder="What should be done differently? (optional)" value={text} onChange={(e) => setText(e.target.value)} /><Button tone="main" disabled={busy} onClick={() => send("retry", { instructions: text })}>Start again</Button></div>}
      {form === "reassign" && <div className="flex gap-2"><select aria-label="New agent" className={field} value={agent} onChange={(e) => setAgent(e.target.value)}><option value="">Choose an agent</option>{DEVELOPERS.filter((d) => d !== t.agent_key).map((d) => <option key={d} value={d}>{name(d)}</option>)}</select><Button tone="main" disabled={busy || !agent} onClick={() => send("reassign", { agent })}>Reassign</Button></div>}
      {form === "cancel" && <div className="flex gap-2"><Button tone="danger" disabled={busy} onClick={() => send("cancel")}>Yes, cancel it</Button><Button onClick={() => setForm("")}>Keep it</Button></div>}
      <Problem error={error} />
    </div>
  );
}

function Steps({ steps }: { steps: Step[] }) {
  const name = useAgentName();
  return (
    <ol className="space-y-2">
      {steps.map((s, i) => {
        const starts = i === 0 || steps[i - 1].run_id !== s.run_id;
        return (
          <li key={s.id}>
            {starts && <h3 className="mt-3 border-t border-line pt-3 font-medium first:mt-0">{name(s.agent_key)} <span className="font-normal text-soft">{when(s.created_at)}</span></h3>}
            {s.kind === "user" && <details><summary className="cursor-pointer text-soft">{starts ? "Instructions" : "Note from the platform"}</summary><Code>{s.text}</Code></details>}
            {s.kind === "discarded" && <p className="text-warn">A reply that was not usable was discarded.</p>}
            {s.kind === "model" && s.text && <p className="whitespace-pre-wrap">{s.text}</p>}
            {s.kind === "model" && s.calls.map((c) => <details key={c.id}><summary className="cursor-pointer"><span className="font-mono text-xs">{c.name}</span> <span className="text-soft">{target(c.input)}</span></summary><Code>{JSON.stringify(c.input, null, 2)}</Code></details>)}
            {s.kind === "tool_results" && s.results.map((r) => <details key={r.id} className="pl-4"><summary className={`cursor-pointer text-xs ${r.is_error ? "text-bad" : "text-soft"}`}>{r.is_error ? "Refused or failed" : "Result"}</summary><Code>{r.content}</Code></details>)}
          </li>
        );
      })}
    </ol>
  );
}

const target = (input: Record<string, unknown>) => (Array.isArray(input?.argv) ? input.argv.join(" ") : String(input?.path ?? input?.update ?? input?.query ?? input?.pattern ?? ""));
