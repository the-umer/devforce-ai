"use client";

import { useState } from "react";
import { Board } from "@/components/board";
import { Loading, Page, ProjectFilter } from "@/components/ui";
import { useApi } from "@/lib/api";
import type { Task } from "@/lib/types";

export default function TasksPage() {
  const [project, setProject] = useState("");
  const tasks = useApi<Task[]>(`/tasks${project ? `?project_id=${project}` : ""}`);
  return (
    <Page title="Tasks" about="A task moves by itself as agents work. It reaches Completed only when its checks have passed." actions={<ProjectFilter value={project} onChange={setProject} />}>
      <Loading of={tasks} />
      {tasks.data && <Board tasks={tasks.data} showProject={!project} />}
    </Page>
  );
}
