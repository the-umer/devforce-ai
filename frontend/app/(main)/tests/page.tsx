"use client";

import { useState } from "react";
import { Badge, Code, Empty, Loading, Page, ProjectFilter, TaskLink } from "@/components/ui";
import { useApi } from "@/lib/api";
import { when, words } from "@/lib/format";
import type { TestReport, TestReportDetail } from "@/lib/types";

const TRIGGERS: Record<string, string> = {
  agent: "Run by an agent", evidence_gate: "Check after work", testing_gate: "Check after testing", merge_gate: "Check before merging",
  validation: "Final validation", baseline: "Before the project started", audit_gate: "Security check",
};

export default function TestsPage() {
  const [project, setProject] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const reports = useApi<TestReport[]>(`/test-reports${project ? `?project_id=${project}` : ""}`);
  return (
    <Page title="Testing reports" about="Results are read from the report files of real test runs. A run that did not happen is shown as not executed." actions={<ProjectFilter value={project} onChange={setProject} />}>
      <Loading of={reports} />
      {reports.data?.length === 0 && <Empty>No tests have been executed yet.</Empty>}
      <ul className="divide-y divide-line rounded-lg border border-line bg-card empty:hidden">
        {reports.data?.map((r) => (
          <li key={r.id} className="px-4 py-3">
            <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
              <Badge value={r.state} />
              <button type="button" className="font-mono text-xs underline" aria-expanded={open === r.id} onClick={() => setOpen(open === r.id ? null : r.id)}>{r.suite}</button>
              <span>{r.passed} passed, {r.failed} failed, {r.skipped} skipped</span>
              {r.coverage_percent !== null && <span className="text-soft">{r.coverage_percent}% of lines covered</span>}
              <span className="ml-auto text-xs text-soft">{TRIGGERS[r.trigger] ?? words(r.trigger)}{r.task_id && <>, <TaskLink id={r.task_id}>{r.task_key}</TaskLink></>}, {r.project_name}, {when(r.created_at)}</span>
            </div>
            {open === r.id && <Detail id={r.id} />}
          </li>
        ))}
      </ul>
    </Page>
  );
}

function Detail({ id }: { id: string }) {
  const report = useApi<TestReportDetail>(`/test-reports/${id}`);
  if (!report.data) return <Loading of={report} />;
  return (
    <div className="mt-3 space-y-3">
      <ul className="space-y-1">
        {report.data.cases.map((c, i) => <li key={i}><Badge value={c.state} /> <span className="ml-1 font-mono text-xs break-all">{c.name}</span>{c.message && <Code>{c.message}</Code>}</li>)}
      </ul>
      {report.data.output_tail && <details><summary className="cursor-pointer text-soft">Output of the test runner</summary><Code>{report.data.output_tail}</Code></details>}
    </div>
  );
}
