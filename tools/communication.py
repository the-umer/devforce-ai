from __future__ import annotations

from pydantic import Field

from database.models import Project, Task
from database.models.enums import AgentKey, MessageType
from database.session import session_scope
from memory.retrieval.store import search
from monitoring.redaction import redact
from tools.base import Tool, ToolContext, ToolInput, ToolResult, untrusted


class ReportProgress(ToolInput):
    update: str = Field(
        min_length=3, max_length=500, description="What you just finished and what comes next."
    )


def report_progress(context: ToolContext, args: ReportProgress) -> ToolResult:
    from backend.tasks.service import send_message

    if context.agent_key == AgentKey.MANAGER:
        return ToolResult("Noted.")
    with session_scope() as session:
        project = session.get_one(Project, context.project_id)
        task = session.get_one(Task, context.task_id)
        task.latest_report = redact(args.update)
        send_message(
            session, project, sender=context.agent_key, receiver=AgentKey.MANAGER, task=task,
            message_type=MessageType.PROGRESS_UPDATE, content={"update": task.latest_report},
        )  # fmt: skip
    return ToolResult("Sent to the Manager Agent.")


class SearchProjectMemory(ToolInput):
    query: str = Field(min_length=2, max_length=300)


def search_project_memory(context: ToolContext, args: SearchProjectMemory) -> ToolResult:
    with session_scope() as session:
        rows = search(session, context.owner_id, context.project_id, args.query)
        found = [untrusted(f"memory: {r.kind} / {r.key}", r.content[:3000]) for r in rows]
    return ToolResult("\n\n".join(found) or "Nothing is saved about that.")


TOOLS = [
    Tool("report_progress", "Tell the Manager Agent and the owner where you are.", ReportProgress, report_progress),
    Tool(
        "search_project_memory", "Search what the team saved about this project: requirements, decisions, code outline, known bugs.",
        SearchProjectMemory, search_project_memory,
    ),
]  # fmt: skip
