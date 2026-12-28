"use client";

import { Download } from "lucide-react";
import { useParams } from "next/navigation";
import { useState } from "react";
import Markdown from "react-markdown";
import { ApprovalCard, Criteria, PastDecision, PlanView } from "@/components/approval";
import { Board } from "@/components/board";
import { EventList } from "@/components/events";
import { Badge, Button, Card, Code, Empty, Loading, Page, Problem, useAction } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { money, when, WORKFLOWS } from "@/lib/format";
import type { Approval, Event, ProjectDetail, Task } from "@/lib/types";

const TABS = ["Board", "Report", "Requirements", "Plan", "Files", "Changes", "Activity"] as const;
const CLOSED = ["completed", "failed", "cancelled"];

export default function ProjectPage() {
  const { id } = useParams<{ id: string }>();
  const [tab, setTab] = useState<(typeof TABS)[number]>("Board");
  const project = useApi<ProjectDetail>(`/projects/${id}`);
  const tasks = useApi<Task[]>(`/tasks?project_id=${id}`);
  const approvals = useApi<Approval[]>(`/approvals?project_id=${id}`);
  const { busy, error, run } = useAction();
  const p = project.data;
  if (!p) return <Page title="Project"><Loading of={project} /></Page>;

  const act = (action: string) => run(async () => { await api(`/projects/${id}/${action}`, { method: "POST" }); await Promise.all([project.mutate(), tasks.mutate(), approvals.mutate()]); });
  const waiting = approvals.data?.filter((a) => a.status === "pending") ?? [];
  const closed = CLOSED.includes(p.status);
  return (
    <Page
      title={p.name}
      about={<span className="flex flex-wrap items-center gap-x-3 gap-y-1"><Badge value={p.status} /><span>{WORKFLOWS[p.workflow]}</span><span>{money(p.cost_usd)} of {money(p.budget_usd)} spent</span><span>Started {when(p.created_at)}</span></span>}
      actions={<>
        {!closed && (p.status === "paused" ? <Button tone="main" disabled={busy} onClick={() => act("resume")}>Resume</Button> : <Button disabled={busy} onClick={() => act("pause")}>Pause</Button>)}
        {!closed && <CancelButton busy={busy} onCancel={() => act("cancel")} />}
        <a href={`/api/v1/projects/${id}/download`} className="inline-flex items-center gap-2 rounded-md border border-line bg-card px-3 py-1.5 font-medium hover:border-soft"><Download size={15} aria-hidden />Download</a>
      </>}
    >
      {p.scripted && <p className="rounded-md border border-warn/50 px-3 py-2 text-warn">The agents&apos; replies in this project come from a prepared script, not from a language model. Tools, tests and checks are real.</p>}
      <Problem error={error} />
      {p.error && <Problem error={p.status === "paused" ? `Paused: ${p.error}` : p.error} />}
      {waiting.map((a) => <ApprovalCard key={a.id} approval={a} showProject={false} />)}

      <ol className="flex flex-wrap gap-x-6 gap-y-2" aria-label="Milestones">
        {p.milestones.map((m) => (
          <li key={m.name} className={m.reached_at ? "text-good" : "text-soft"}>
            <span aria-hidden className={`mr-1.5 inline-block size-2.5 rounded-full border border-current ${m.reached_at ? "bg-current" : ""}`} />
            {m.name}<span className="sr-only">{m.reached_at ? ", reached" : ", not reached"}</span>
          </li>
        ))}
      </ol>

      <div role="tablist" className="flex gap-1 overflow-x-auto border-b border-line">
        {TABS.map((t) => (
          <button key={t} type="button" role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            className={`-mb-px border-b-2 px-3 py-2 ${tab === t ? "border-accent font-medium" : "border-transparent text-soft hover:text-ink"}`}>{t}</button>
        ))}
      </div>

      {tab === "Board" && (tasks.data?.length ? <Board tasks={tasks.data} /> : <Empty>Tasks appear here as soon as the Manager Agent has understood the request.</Empty>)}
      {tab === "Report" && <Report project={p} onChange={() => project.mutate()} decisions={approvals.data?.filter((a) => a.decided_at) ?? []} />}
      {tab === "Requirements" && <Requirements project={p} />}
      {tab === "Plan" && (p.plan.proposal ? <div className="space-y-4"><p>{p.plan.proposal.summary}</p><PlanView tasks={p.plan.proposal.tasks} /></div> : <Empty>There is no plan yet.</Empty>)}
      {tab === "Files" && <Files id={id} />}
      {tab === "Changes" && <Diff id={id} />}
      {tab === "Activity" && <ProjectActivity id={id} />}
    </Page>
  );
}

function CancelButton({ busy, onCancel }: { busy: boolean; onCancel: () => void }) {
  const [sure, setSure] = useState(false);
  if (!sure) return <Button tone="danger" disabled={busy} onClick={() => setSure(true)}>Cancel project</Button>;
  return <><Button tone="danger" disabled={busy} onClick={onCancel}>Yes, cancel for good</Button><Button onClick={() => setSure(false)}>Keep going</Button></>;
}

function Report({ project: p, decisions, onChange }: { project: ProjectDetail; decisions: Approval[]; onChange: () => void }) {
  const r = p.final_report;
  const { busy, error, run } = useAction();
  return (
    <div className="space-y-6">
      {!r.validation && <Empty>The report is written when all tasks are finished and the final version has been tested.</Empty>}
      {r.validation && (
        <Card title="Result">
          <div className="space-y-4">
            <p className="whitespace-pre-wrap">{r.validation.summary}</p>
            {r.resolution?.root_cause && <dl className="space-y-2"><dt className="font-medium">Cause</dt><dd>{r.resolution.root_cause}</dd><dt className="font-medium">Fix</dt><dd>{r.resolution.fix}</dd></dl>}
            <ul className="space-y-1">
              {r.validation.criteria.map((c) => <li key={c.criterion_id} className="flex flex-wrap items-baseline gap-2"><Badge value={c.met ? "passed" : "failed"} label={c.met ? "Met" : "Not met"} /><span className="font-mono text-xs">{c.criterion_id}</span><span className="text-soft">{c.evidence}</span></li>)}
            </ul>
            {r.validation.known_limitations.length > 0 && <div><h3 className="font-medium">Known limitations</h3><ul className="list-disc pl-5">{r.validation.known_limitations.map((l) => <li key={l}>{l}</li>)}</ul></div>}
          </div>
        </Card>
      )}
      {r.suites && (
        <Card title="Tests on the final version">
          {r.suites.length ? <ul className="space-y-1">{r.suites.map((s) => <li key={s.suite} className="flex flex-wrap items-baseline gap-3"><Badge value={s.state} /><span className="font-mono text-xs">{s.suite}</span><span className="text-soft">{s.passed} passed, {s.failed} failed, {s.skipped} skipped{s.coverage_percent !== null && `, ${s.coverage_percent}% of lines covered`}</span></li>)}</ul> : <Empty>No tests were executed.</Empty>}
          {r.checks?.filter((c) => !c.passed).map((c) => <details key={c.name} className="mt-3"><summary className="cursor-pointer"><Badge value={c.informational ? "minor" : "failed"} label={c.informational ? "Known before" : "Failed"} /> {c.name}</summary><Code>{c.detail}</Code></details>)}
        </Card>
      )}
      {p.repository && p.status === "completed" && (
        <Card title="GitHub">
          {p.pull_request_url ? <a className="underline" href={p.pull_request_url} target="_blank" rel="noreferrer">Open the pull request</a> : (
            <div className="space-y-3">
              <p>Push the result to a new branch of <span className="font-mono">{p.repository}</span> and open a pull request. The default branch is not touched.</p>
              <Problem error={error} />
              <Button disabled={busy} onClick={() => run(async () => { await api(`/projects/${p.id}/github/pull-request`, { method: "POST" }); onChange(); })}>Publish as pull request</Button>
            </div>
          )}
        </Card>
      )}
      {decisions.length > 0 && <Card title="Your decisions"><ul className="divide-y divide-line">{decisions.map((d) => <PastDecision key={d.id} approval={d} />)}</ul></Card>}
    </div>
  );
}

function Requirements({ project: p }: { project: ProjectDetail }) {
  const intake = p.plan.intake;
  return (
    <div className="space-y-6">
      <Card title="Your request"><p className="whitespace-pre-wrap">{p.request}</p></Card>
      {intake && <Card title="How the Manager Agent understood it"><p>{intake.summary}</p>{intake.assumptions.length > 0 && <><h3 className="mt-3 font-medium">Assumptions</h3><ul className="list-disc pl-5">{intake.assumptions.map((a) => <li key={a}>{a}</li>)}</ul></>}</Card>}
      {["functional", "non_functional", "story"].map((kind) => {
        const items = p.requirements.filter((r) => r.kind === kind);
        return items.length > 0 && (
          <Card key={kind} title={{ functional: "Functional requirements", non_functional: "Non-functional requirements", story: "User stories" }[kind]}>
            <ul className="space-y-3">{items.map((r) => <li key={r.key}><p><span className="mr-2 font-mono text-xs text-soft">{r.key}</span>{r.text}</p><div className="mt-1 pl-4"><Criteria items={r.acceptance_criteria} /></div></li>)}</ul>
          </Card>
        );
      })}
    </div>
  );
}

function Files({ id }: { id: string }) {
  const files = useApi<string[]>(`/projects/${id}/files`);
  const [path, setPath] = useState<string | null>(null);
  const content = useApi<string>(path ? `/projects/${id}/file?path=${encodeURIComponent(path)}` : null, { keepPreviousData: false });
  if (!files.data) return <Loading of={files} />;
  return (
    <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
      <ul className="max-h-[70vh] overflow-auto rounded-lg border border-line bg-card p-2">
        {files.data.map((f) => <li key={f}><button type="button" onClick={() => setPath(f)} aria-current={path === f} className={`block w-full truncate rounded px-2 py-1 text-left font-mono text-xs ${path === f ? "bg-accent/12 text-accent" : "hover:bg-ink/5"}`} title={f}>{f}</button></li>)}
      </ul>
      <div className="min-w-0">
        {!path && <Empty>Choose a file.</Empty>}
        {path && <Loading of={content} />}
        {path && content.data !== undefined && (path.endsWith(".md") ? <div className="prose rounded-lg border border-line bg-card p-5"><Markdown>{content.data}</Markdown></div> : <pre className="max-h-[70vh] overflow-auto rounded-lg border border-line bg-card p-4 text-xs leading-relaxed">{content.data}</pre>)}
      </div>
    </div>
  );
}

function Diff({ id }: { id: string }) {
  const diff = useApi<string>(`/projects/${id}/diff`);
  if (diff.data === undefined) return <Loading of={diff} />;
  if (!diff.data) return <Empty>Nothing differs from the main branch.</Empty>;
  return (
    <pre className="max-h-[75vh] overflow-auto rounded-lg border border-line bg-card p-4 text-xs leading-relaxed">
      {diff.data.split("\n").slice(0, 6000).map((line, i) => (
        <span key={i} className={`block ${line.startsWith("diff ") ? "mt-3 font-semibold" : line.startsWith("+") ? "text-good" : line.startsWith("-") ? "text-bad" : "text-soft"}`}>{line || " "}</span>
      ))}
    </pre>
  );
}

function ProjectActivity({ id }: { id: string }) {
  const events = useApi<Event[]>(`/activity?project_id=${id}&limit=300`);
  return events.data ? <Card><EventList events={events.data} /></Card> : <Loading of={events} />;
}
