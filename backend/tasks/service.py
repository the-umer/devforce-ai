"""The shared task system: statuses, assignments, messages and the owner's controls."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.orm import Session, aliased

from agents.contracts import AcceptanceCriterion, TaskAssignment
from database.models import (
    AgentMessage,
    ApprovalRequest,
    Project,
    Task,
    TaskDependency,
)
from database.models import TaskAssignment as AssignmentRow
from database.models.base import utcnow
from database.models.enums import (
    PRIORITY_ORDER,
    PROJECT_CLOSED,
    AgentKey,
    ApprovalStatus,
    MessageType,
    Priority,
    ProjectStatus,
    TaskOutcome,
    TaskStatus,
)
from monitoring.events import emit


class TaskError(ValueError):
    pass


ACTIVE = (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS, TaskStatus.UNDER_REVIEW, TaskStatus.TESTING)


def send_message(
    session: Session, project: Project, *, sender: str, receiver: str, message_type: MessageType, content: dict[str, Any],
    task: Task | None = None, priority: Priority = Priority.NORMAL,
) -> None:  # fmt: skip
    if AgentKey.MANAGER not in (sender, receiver):
        raise TaskError("agents communicate only with the Manager Agent")
    session.add(
        AgentMessage(
            sender_agent_id=sender, receiver_agent_id=receiver, project_id=project.id, task_id=task.id if task else None,
            message_type=message_type, message_content=content, timestamp=utcnow(), priority=priority,
        )
    )  # fmt: skip
    emit(
        session, "agent.message", actor=sender, summary=f"{message_type.replace('_', ' ').capitalize()}, to {receiver.replace('_', ' ')}", project=project,
        task_id=task.id if task else None, data={"message_type": message_type},
    )  # fmt: skip


def set_status(
    session: Session, project: Project, task: Task, status: TaskStatus, *, actor: str, reason: str = ""
) -> None:
    if status == TaskStatus.COMPLETED:
        raise TaskError("only complete_task may complete a task")
    if task.status == status and (task.blocked_reason or "") == reason:
        return
    task.status = status
    task.blocked_reason = reason if status == TaskStatus.BLOCKED else None
    if status == TaskStatus.IN_PROGRESS and not task.started_at:
        task.started_at = utcnow()
    emit(
        session, "task.status", actor=actor, summary=f"{task.key} is {status.replace('_', ' ')}" + (f": {reason}" if reason else ""),
        project=project, task_id=task.id, data={"status": status, "key": task.key},
    )  # fmt: skip


def assign(session: Session, project: Project, task: Task, agent: str, *, by: str) -> None:
    end_assignment(session, task, "reassigned")
    session.add(AssignmentRow(task_id=task.id, agent_key=agent, assigned_by=by, attempt=task.attempt))
    send_message(
        session, project, sender=AgentKey.MANAGER, receiver=agent, task=task, priority=Priority(task.priority),
        message_type=MessageType.TASK_ASSIGNMENT if agent == task.agent_key else MessageType.TASK_REASSIGNMENT,
        content=describe(session, project, task, agent).model_dump(mode="json"),
    )  # fmt: skip


def end_assignment(session: Session, task: Task, outcome: str) -> None:
    session.execute(
        update(AssignmentRow)
        .where(AssignmentRow.task_id == task.id, AssignmentRow.ended_at.is_(None))
        .values(ended_at=utcnow(), outcome=outcome)
    )
    session.flush()


def describe(session: Session, project: Project, task: Task, agent: str | None = None) -> TaskAssignment:
    """The structured assignment that an agent receives."""
    dependencies = session.scalars(
        select(Task.key)
        .join(TaskDependency, TaskDependency.depends_on_id == Task.id)
        .where(TaskDependency.task_id == task.id)
    )
    return TaskAssignment(
        task_id=str(task.id), task_key=task.key, project_id=str(project.id), project_name=project.name, title=task.title,
        description=task.description, assigned_agent=AgentKey(agent or task.agent_key), required_inputs=task.required_inputs,
        expected_outputs=task.expected_outputs, dependencies=sorted(dependencies), priority=Priority(task.priority),
        acceptance_criteria=[AcceptanceCriterion.model_validate(c) for c in task.acceptance_criteria],
        requirement_keys=task.requirement_keys, write_paths=task.write_paths, deadline=task.deadline, status=task.status,
        requires_approval=task.requires_approval, attempt=task.attempt, max_attempts=task.max_attempts,
    )  # fmt: skip


def create_task(session: Session, project: Project, depends_on: list[Task], **fields: Any) -> Task:
    number = session.scalar(select(func.count()).select_from(Task).where(Task.project_id == project.id)) or 0
    task = Task(project_id=project.id, key=f"T-{number + 1:03d}", max_attempts=project.max_attempts, **fields)
    task.status = TaskStatus.BACKLOG if depends_on else TaskStatus.PENDING
    session.add(task)
    session.flush()
    for other in depends_on:
        session.add(TaskDependency(task_id=task.id, depends_on_id=other.id, project_id=project.id))
    emit(
        session, "task.created", actor=AgentKey.MANAGER, summary=f"{task.key} {task.title}", project=project,
        task_id=task.id, data={"agent": task.agent_key, "key": task.key},
    )  # fmt: skip
    session.flush()
    return task


def complete_task(
    session: Session, project: Project, task: Task, evidence: dict[str, Any], commit: str | None
) -> None:
    """The only way a task becomes completed. The database rejects it without passing evidence."""
    if not evidence.get("passed"):
        raise TaskError("a task cannot be completed without passing evidence")
    task.completion_evidence = evidence
    task.status = TaskStatus.COMPLETED
    task.outcome = TaskOutcome.SUCCEEDED
    task.blocked_reason = None
    task.merged_commit = commit
    task.completed_at = utcnow()
    task.active_agent = None
    end_assignment(session, task, "completed")
    project.needs_advance = True
    emit(
        session, "task.completed", actor=AgentKey.MANAGER, summary=f"{task.key} {task.title}", project=project,
        task_id=task.id, data={"key": task.key, "attempts": task.attempt},
    )  # fmt: skip
    session.flush()
    release_dependents(session, project)


def release_dependents(session: Session, project: Project) -> None:
    """Move tasks from backlog to pending once everything they need is completed."""
    needed = aliased(Task)
    waiting = exists(
        select(1)
        .select_from(TaskDependency)
        .join(needed, needed.id == TaskDependency.depends_on_id)
        .where(TaskDependency.task_id == Task.id, needed.status != TaskStatus.COMPLETED)
    )
    ready = session.scalars(
        select(Task).where(
            Task.project_id == project.id, Task.status == TaskStatus.BACKLOG, Task.outcome.is_(None), ~waiting
        )
    )
    for task in ready.all():
        set_status(session, project, task, TaskStatus.PENDING, actor=AgentKey.MANAGER)


def close_unfinished(
    session: Session, project: Project, task: Task, outcome: TaskOutcome, *, actor: str, reason: str
) -> None:
    task.outcome = outcome
    task.active_agent = None
    set_status(session, project, task, TaskStatus.BLOCKED, actor=actor, reason=reason)
    end_assignment(session, task, outcome)
    session.execute(
        update(ApprovalRequest)
        .where(ApprovalRequest.task_id == task.id, ApprovalRequest.status == ApprovalStatus.PENDING)
        .values(status=ApprovalStatus.WITHDRAWN)
    )
    project.needs_advance = True
    emit(
        session, f"task.{outcome}", actor=actor, summary=f"{task.key} {task.title}: {reason}", project=project,
        task_id=task.id, data={"key": task.key},
    )  # fmt: skip


# --- Claiming work ------------------------------------------------------------


def claim_task(session: Session, worker: str, lease_seconds: int) -> Task | None:
    """Take one task that can run now. Safe with several workers."""
    now = utcnow()
    free = or_(Task.lease_expires_at.is_(None), Task.lease_expires_at < now)
    running = aliased(Task)
    active_count = (
        select(func.count())
        .select_from(running)
        .where(running.project_id == Task.project_id, running.lease_expires_at >= now)
        .correlate(Task)
        .scalar_subquery()
    )
    runnable = or_(
        Task.status == TaskStatus.PENDING,
        Task.resume_ready,
        # Lease ran out while working: the previous worker is gone, so continue from the checkpoint.
        and_(Task.status.in_(ACTIVE), Task.lease_owner.is_not(None)),
    )
    task = session.scalar(
        select(Task)
        .join(Project, Project.id == Task.project_id)
        .where(
            runnable, free, ~Task.paused, Task.outcome.is_(None),
            or_(Task.not_before.is_(None), Task.not_before <= now),
            Project.status.in_([ProjectStatus.PLANNING, ProjectStatus.IN_PROGRESS]),
            active_count < Project.max_parallel_tasks,
        )
        .order_by(*(Task.priority == p for p in sorted(PRIORITY_ORDER, key=lambda p: -PRIORITY_ORDER[p])), Task.created_at)
        .limit(1)
        .with_for_update(of=Task, skip_locked=True)
    )  # fmt: skip
    if task:
        task.lease_owner = worker
        task.lease_expires_at = now + timedelta(seconds=lease_seconds)
        task.resume_ready = False
    return task


# --- Owner controls -------------------------------------------------------------


def _open(project: Project, task: Task) -> None:
    if project.status in PROJECT_CLOSED:
        raise TaskError("This project is closed.")
    if task.status == TaskStatus.COMPLETED or task.outcome == TaskOutcome.CANCELLED:
        raise TaskError("This task is already finished.")


def pause_task(session: Session, project: Project, task: Task) -> None:
    _open(project, task)
    if task.paused:
        raise TaskError("This task is already paused.")
    task.paused = True
    emit(
        session,
        "task.paused",
        actor="owner",
        summary=f"{task.key} {task.title}",
        project=project,
        task_id=task.id,
    )


def resume_task(session: Session, project: Project, task: Task) -> None:
    _open(project, task)
    if not task.paused:
        raise TaskError("This task is not paused.")
    task.paused = False
    if task.status in ACTIVE:
        task.resume_ready = True
    emit(
        session,
        "task.resumed",
        actor="owner",
        summary=f"{task.key} {task.title}",
        project=project,
        task_id=task.id,
    )


def cancel_task(session: Session, project: Project, task: Task) -> None:
    _open(project, task)
    close_unfinished(
        session, project, task, TaskOutcome.CANCELLED, actor="owner", reason="cancelled by the owner"
    )


CODE_AGENTS = {
    AgentKey.BACKEND_DEVELOPER,
    AgentKey.FRONTEND_DEVELOPER,
    AgentKey.DATABASE_ENGINEER,
    AgentKey.DEBUGGER,
}


def restart_task(
    session: Session, project: Project, task: Task, *, actor: str, instructions: str = ""
) -> None:
    """A fresh start with a full set of attempts. Files already written are kept."""
    if instructions.strip():
        task.description += f"\n\nAdditional instructions from the owner:\n{instructions.strip()}"
    task.generation += 1
    task.attempt = 1
    task.outcome = None
    task.paused = False
    task.resume_ready = False
    task.lease_owner = task.lease_expires_at = None
    task.provider_failures = 0
    task.not_before = None
    end_assignment(session, task, "restarted")
    session.execute(
        update(ApprovalRequest)
        .where(ApprovalRequest.task_id == task.id, ApprovalRequest.status == ApprovalStatus.PENDING)
        .values(status=ApprovalStatus.WITHDRAWN)
    )
    set_status(session, project, task, TaskStatus.PENDING, actor=actor)


def reassign_task(session: Session, project: Project, task: Task, agent: AgentKey) -> None:
    _open(project, task)
    if task.agent_key not in CODE_AGENTS or agent not in CODE_AGENTS:
        raise TaskError("Only implementation tasks can be reassigned, and only to another developer.")
    if agent == task.agent_key:
        raise TaskError("The task already belongs to this agent.")
    if task.lease_expires_at and task.lease_expires_at > utcnow():
        raise TaskError("The task is running. Pause it first, then reassign it.")
    previous, task.agent_key = task.agent_key, agent
    restart_task(session, project, task, actor="owner")
    emit(
        session, "task.reassigned", actor="owner", summary=f"{task.key} moved from {previous} to {agent}", project=project,
        task_id=task.id,
    )  # fmt: skip


def project_tasks(session: Session, project_id: uuid.UUID) -> list[Task]:
    return list(session.scalars(select(Task).where(Task.project_id == project_id).order_by(Task.key)))
