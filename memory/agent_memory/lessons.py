"""What an agent remembers across projects of the same owner."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import AgentMemory, Task
from monitoring.redaction import redact


def save_lesson(session: Session, owner_id: uuid.UUID, agent_key: str, task: Task, lesson: str) -> None:
    """Called only after the task passed its checks, so failed ideas are not remembered as lessons."""
    if lesson.strip():
        session.add(
            AgentMemory(
                owner_id=owner_id, agent_key=agent_key, project_id=task.project_id, task_id=task.id, kind="lesson",
                content=redact(lesson.strip())[:500],
            )
        )  # fmt: skip


def recent_lessons(session: Session, owner_id: uuid.UUID, agent_key: str, limit: int = 8) -> list[str]:
    rows = session.scalars(
        select(AgentMemory.content)
        .where(
            AgentMemory.owner_id == owner_id, AgentMemory.agent_key == agent_key, AgentMemory.kind == "lesson"
        )
        .order_by(AgentMemory.created_at.desc())
        .limit(limit)
    )
    return list(rows)
