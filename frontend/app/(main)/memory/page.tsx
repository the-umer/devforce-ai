"use client";

import { type FormEvent, useState } from "react";
import { Button, Card, Code, Empty, field, Loading, Page } from "@/components/ui";
import { useApi } from "@/lib/api";
import { when, words } from "@/lib/format";
import type { Agent, Memory, Project } from "@/lib/types";

export default function MemoryPage() {
  const projects = useApi<Project[]>("/projects");
  const agents = useApi<Agent[]>("/agents");
  const [chosen, setChosen] = useState("");
  const [query, setQuery] = useState("");
  const id = chosen || projects.data?.[0]?.id;
  const memory = useApi<Memory[]>(id ? `/projects/${id}/memory?query=${encodeURIComponent(query)}` : null);
  const lessons = agents.data?.filter((a) => a.lessons.length) ?? [];
  const search = (event: FormEvent<HTMLFormElement>) => { event.preventDefault(); setQuery(String(new FormData(event.currentTarget).get("query") ?? "")); };
  return (
    <Page title="Project memory" about="What the team knows about a project. Other projects cannot read it, and credentials are removed before anything is saved.">
      <div className="flex flex-wrap gap-2">
        <select aria-label="Project" className={`${field} w-auto`} value={id ?? ""} onChange={(e) => setChosen(e.target.value)}>{projects.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
        <form onSubmit={search} className="flex grow gap-2"><input name="query" aria-label="Search" placeholder="Search this project's memory" className={field} /><Button type="submit">Search</Button></form>
      </div>
      {!id && <Empty>Memory appears once you have a project.</Empty>}
      {id && <Loading of={memory} />}
      {memory.data && <Card>{memory.data.length ? (
        <ul className="divide-y divide-line">
          {memory.data.map((m) => <li key={m.id} className="py-2"><details><summary className="cursor-pointer"><span className="mr-2 text-soft">{words(m.kind)}</span><span className="font-medium break-all">{m.key}</span><span className="ml-2 text-xs text-soft">{m.source && `from ${m.source}, `}{when(m.updated_at)}</span></summary><div className="mt-2"><Code>{m.content}</Code></div></details></li>)}
        </ul>
      ) : <Empty>{query ? "Nothing matches." : "Nothing saved yet."}</Empty>}</Card>}
      {lessons.length > 0 && <Card title="Lessons the agents carry into new projects"><ul className="space-y-3">{lessons.map((a) => <li key={a.key}><span className="font-medium">{a.display_name}</span><ul className="list-disc pl-5">{a.lessons.map((l, i) => <li key={i}>{l}</li>)}</ul></li>)}</ul></Card>}
    </Page>
  );
}
