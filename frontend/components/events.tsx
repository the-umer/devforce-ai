"use client";

import { useAgentName } from "@/lib/api";
import { when, words } from "@/lib/format";
import type { Event } from "@/lib/types";
import { TaskLink } from "./ui";

export function EventList({ events }: { events: Event[] }) {
  const name = useAgentName();
  return (
    <ul className="divide-y divide-line">
      {events.map((e) => (
        <li key={e.id} className="grid gap-x-3 py-2 sm:grid-cols-[5.5rem_10rem_1fr]">
          <time className="text-xs leading-6 text-soft" dateTime={e.created_at}>{when(e.created_at)}</time>
          <span className="truncate text-soft">{name(e.actor)}</span>
          <span className="min-w-0 break-words">
            <span className="mr-2 text-soft">{words(e.event.replace(".", " "))}</span>
            {e.task_id ? <TaskLink id={e.task_id}>{e.summary || "Open task"}</TaskLink> : e.summary}
          </span>
        </li>
      ))}
    </ul>
  );
}
