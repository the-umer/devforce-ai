"""Creating projects and the owner's controls over them."""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.tasks.service import ACTIVE, close_unfinished, project_tasks
from database.models import ApprovalRequest, Project, ProjectMilestone, Task
from database.models.base import utcnow
from database.models.enums import (
    PROJECT_CLOSED,
    ApprovalStatus,
    ProjectStatus,
    TaskOutcome,
    TaskStatus,
    WorkflowType,
)
from monitoring.events import emit


class ProjectError(ValueError):
    pass


MILESTONES = {
    WorkflowType.NEW_APP: [
        "Requirements and design",
        "Plan approved",
        "Features built",
        "Quality checks passed",
        "Accepted by you",
    ],
    WorkflowType.MODIFY_REPO: [
        "Change understood",
        "Plan approved",
        "Change built",
        "Quality checks passed",
        "Accepted by you",
    ],
    WorkflowType.DEBUG: ["Bug reproduced", "Bug fixed", "Accepted by you"],
}


def create_project(
    session: Session, owner_id: uuid.UUID, *, name: str, request: str, workflow: WorkflowType, source: dict[str, Any] | None = None,
    budget_usd: float | None = None, require_plan_approval: bool = True, max_parallel_tasks: int | None = None,
    max_attempts: int | None = None,
) -> Project:  # fmt: skip
    settings = get_settings()
    source = dict(source or {})
    if workflow == WorkflowType.NEW_APP:
        source = {"type": "new"}
    elif source.get("type") == "folder":
        source["path"] = str(
            import_folder(source.get("path", "")).relative_to(settings.import_root.resolve())
        )
    elif source.get("type") != "github" or not source.get("full_name"):
        raise ProjectError("Choose the repository or folder that the project works on.")
    project = Project(
        owner_id=owner_id, name=name.strip(), request=request.strip(), workflow=workflow, source=source,
        budget_usd=settings.project_budget_usd if budget_usd is None else budget_usd,
        require_plan_approval=require_plan_approval,
        max_parallel_tasks=max_parallel_tasks or settings.project_max_parallel_tasks,
        max_attempts=max_attempts or settings.task_max_attempts,
    )  # fmt: skip
    session.add(project)
    session.flush()
    for position, title in enumerate(MILESTONES[workflow]):
        session.add(ProjectMilestone(project_id=project.id, position=position, name=title))
    emit(
        session,
        "project.created",
        actor="owner",
        summary=project.name,
        project=project,
        data={"workflow": workflow},
    )
    return project


def import_folder(relative: str) -> Path:
    """Only folders inside IMPORT_ROOT can be imported."""
    root = get_settings().import_root.resolve()
    path = (root / relative).resolve()
    if path == root or not path.is_relative_to(root) or not path.is_dir():
        raise ProjectError("That folder does not exist in the import folder.")
    return path


def reach_milestone(session: Session, project: Project, position: int) -> None:
    milestone = session.scalar(
        select(ProjectMilestone).where(
            ProjectMilestone.project_id == project.id, ProjectMilestone.position == position
        )
    )
    if milestone and not milestone.reached_at:
        milestone.reached_at = utcnow()
        emit(session, "milestone.reached", actor="platform", summary=milestone.name, project=project)


def set_project_status(
    session: Session, project: Project, status: ProjectStatus, *, actor: str, reason: str = ""
) -> None:
    if project.status == status:
        return
    project.status = status
    if status in PROJECT_CLOSED:
        project.completed_at = utcnow()
        project.needs_advance = False
    event = {
        ProjectStatus.COMPLETED: "project.completed",
        ProjectStatus.FAILED: "project.failed",
        ProjectStatus.AWAITING_SIGNOFF: "project.awaiting_signoff",
    }.get(status, "project.status")
    emit(
        session, event, actor=actor, project=project, data={"status": status},
        summary=f"{project.name} is {status.replace('_', ' ')}" + (f": {reason}" if reason else ""),
    )  # fmt: skip


def pause_project(session: Session, project: Project, *, reason: str = "", actor: str = "owner") -> None:
    if project.status in PROJECT_CLOSED or project.status == ProjectStatus.PAUSED:
        raise ProjectError(f"This project is {project.status}.")
    project.status_before_pause = project.status
    project.error = reason or None
    set_project_status(session, project, ProjectStatus.PAUSED, actor=actor, reason=reason)


def resume_project(session: Session, project: Project) -> None:
    if project.status != ProjectStatus.PAUSED:
        raise ProjectError("This project is not paused.")
    project.error = None
    project.provider_failures = 0
    project.not_before = None
    project.needs_advance = True
    set_project_status(
        session, project, ProjectStatus(project.status_before_pause or "in_progress"), actor="owner"
    )
    project.status_before_pause = None
    # Continuing a task that is still waiting for a decision is harmless: it finds the same request and waits again.
    session.execute(
        update(Task)
        .where(
            Task.project_id == project.id,
            Task.outcome.is_(None),
            Task.status.in_([*ACTIVE, TaskStatus.BLOCKED]),
        )
        .values(resume_ready=True, not_before=None, provider_failures=0)
    )


def cancel_project(session: Session, project: Project, *, actor: str = "owner", reason: str = "") -> None:
    close_project(session, project, ProjectStatus.CANCELLED, actor=actor, reason=reason)


def close_project(
    session: Session, project: Project, status: ProjectStatus, *, actor: str, reason: str
) -> None:
    if project.status in PROJECT_CLOSED:
        raise ProjectError(f"This project is already {project.status}.")
    for task in project_tasks(session, project.id):
        if not task.outcome:
            close_unfinished(
                session, project, task, TaskOutcome.CANCELLED, actor=actor, reason=f"the project was {status}"
            )
    session.execute(
        update(ApprovalRequest)
        .where(ApprovalRequest.project_id == project.id, ApprovalRequest.status == ApprovalStatus.PENDING)
        .values(status=ApprovalStatus.WITHDRAWN)
    )
    project.error = reason if status == ProjectStatus.FAILED else None
    set_project_status(session, project, status, actor=actor, reason=reason)


def claim_project(session: Session, worker: str, lease_seconds: int) -> Project | None:
    now = utcnow()
    project = session.scalar(
        select(Project)
        .where(
            # A lease that ran out without being released means that the previous worker died here.
            or_(Project.needs_advance, Project.lease_owner.is_not(None)),
            or_(Project.lease_expires_at.is_(None), Project.lease_expires_at < now),
            or_(Project.not_before.is_(None), Project.not_before <= now),
            Project.status.not_in([*PROJECT_CLOSED, ProjectStatus.PAUSED]),
        )
        .order_by(Project.updated_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if project:
        project.lease_owner = worker
        project.lease_expires_at = now + timedelta(seconds=lease_seconds)
        project.needs_advance = False
    return project
