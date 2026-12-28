"use client";

import { useState } from "react";
import { EventList } from "@/components/events";
import { Button, Card, Empty, field, Loading, Page, ProjectFilter } from "@/components/ui";
import { useApi } from "@/lib/api";
import type { Event } from "@/lib/types";

const KINDS = [["", "Everything"], ["task.", "Tasks"], ["tool.", "Tool calls"], ["tool.denied", "Refused tool calls"], ["gate.", "Checks"], ["approval.", "Approvals"], ["project.", "Projects"], ["review.", "Reviews"]];

export default function ActivityPage() {
  const [project, setProject] = useState("");
  const [kind, setKind] = useState("");
  const [limit, setLimit] = useState(100);
  const query = new URLSearchParams({ limit: String(limit), event: kind, ...(project && { project_id: project }) });
  const events = useApi<Event[]>(`/activity?${query}`);
  return (
    <Page title="Activity logs" about="A permanent record. Entries cannot be changed or removed." actions={<>
      <select aria-label="Kind of event" className={`${field} w-auto`} value={kind} onChange={(e) => setKind(e.target.value)}>{KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
      <ProjectFilter value={project} onChange={setProject} />
    </>}>
      <Loading of={events} />
      {events.data && <Card>{events.data.length ? <EventList events={events.data} /> : <Empty>Nothing recorded.</Empty>}</Card>}
      {events.data && events.data.length >= limit && limit < 500 && <Button onClick={() => setLimit(500)}>Show more</Button>}
    </Page>
  );
}
