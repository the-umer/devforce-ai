"""Records what happens. One row in audit_logs per event; the dashboard streams those rows.

Phase 2 and 3 channels (email, meetings, calls) subscribe here: see integrations/interfaces.py.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from database.models import AuditLog, Notification, Project

# Events the owner is notified about, with their level.
NOTIFY = {
    "approval.requested": "important",
    "task.escalated": "critical",
    "project.completed": "important",
    "project.failed": "critical",
    "project.awaiting_signoff": "important",
    "milestone.reached": "normal",
    "budget.reached": "important",
}


def emit(
    session: Session,
    event: str,
    *,
    actor: str,
    summary: str = "",
    project: Project | None = None,
    task_id: uuid.UUID | None = None,
    owner_id: uuid.UUID | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    owner = project.owner_id if project else owner_id
    session.add(
        AuditLog(
            owner_id=owner,
            project_id=project.id if project else None,
            task_id=task_id,
            actor=actor,
            event=event,
            summary=summary[:2000],
            data=data or {},
        )
    )
    if event in NOTIFY and owner:
        session.add(
            Notification(
                user_id=owner,
                project_id=project.id if project else None,
                event=event,
                level=NOTIFY[event],
                title=(f"{project.name}: " if project else "")[:120] + summary[:110],
                body=summary,
            )
        )


def read_events(
    session: Session, owner_id: uuid.UUID, cursor: tuple[int, int], limit: int = 200
) -> list[AuditLog]:
    """Events after the cursor. Rows are held back until no older transaction can still commit."""
    xid, last_id = cursor
    return list(
        session.scalars(
            select(AuditLog)
            .where(
                AuditLog.owner_id == owner_id,
                text("(audit_logs.xid, audit_logs.id) > (:xid, :last_id)").bindparams(
                    xid=xid, last_id=last_id
                ),
                text("audit_logs.xid < (pg_snapshot_xmin(pg_current_snapshot())::text)::bigint"),
            )
            .order_by(AuditLog.xid, AuditLog.id)
            .limit(limit)
        )
    )


def latest_cursor(session: Session) -> tuple[int, int]:
    row = session.execute(
        text(
            "SELECT xid, id FROM audit_logs WHERE xid < (pg_snapshot_xmin(pg_current_snapshot())::text)::bigint "
            "ORDER BY xid DESC, id DESC LIMIT 1"
        )
    ).first()
    return (row[0], row[1]) if row else (0, 0)
