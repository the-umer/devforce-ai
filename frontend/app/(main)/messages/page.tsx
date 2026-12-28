"use client";

import { useState } from "react";
import { MessageList } from "@/components/messages";
import { Card, Empty, Loading, Page, ProjectFilter } from "@/components/ui";
import { useApi } from "@/lib/api";
import type { Message } from "@/lib/types";

export default function MessagesPage() {
  const [project, setProject] = useState("");
  const messages = useApi<Message[]>(`/messages${project ? `?project_id=${project}` : ""}`);
  return (
    <Page title="Agent communication" about="Agents talk only to the Manager Agent, in structured messages. Open one to see its content." actions={<ProjectFilter value={project} onChange={setProject} />}>
      <Loading of={messages} />
      {messages.data && <Card>{messages.data.length ? <MessageList messages={messages.data} /> : <Empty>No messages yet.</Empty>}</Card>}
    </Page>
  );
}
