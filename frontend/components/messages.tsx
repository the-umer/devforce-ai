"use client";

import { useAgentName } from "@/lib/api";
import { when, words } from "@/lib/format";
import type { Message } from "@/lib/types";
import { Code } from "./ui";

export function MessageList({ messages, compact = false }: { messages: Message[]; compact?: boolean }) {
  const name = useAgentName();
  return (
    <ul className="divide-y divide-line">
      {messages.map((m) => (
        <li key={m.id} className="py-2">
          <details>
            <summary className="cursor-pointer">
              <span className="font-medium">{name(m.sender_agent_id)}</span> <span className="text-soft">to</span> <span className="font-medium">{name(m.receiver_agent_id)}</span>
              <span className="ml-2 text-soft">{words(m.message_type.toLowerCase())}</span>
              <span className="ml-2 text-xs text-soft">{when(m.timestamp)}{["high", "critical"].includes(m.priority) && `, ${m.priority} priority`}</span>
              {!compact && <span className="mt-0.5 line-clamp-1 text-soft">{gist(m.message_content)}</span>}
            </summary>
            <div className="mt-2"><Code>{JSON.stringify(m.message_content, null, 2)}</Code></div>
          </details>
        </li>
      ))}
    </ul>
  );
}

function gist(content: Message["message_content"]): string {
  const report = (content.submitted ?? content.report ?? content) as Record<string, unknown>;
  return String(content.update ?? content.problems ?? report.summary ?? report.fix ?? content.title ?? "");
}
