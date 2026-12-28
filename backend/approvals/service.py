"""Creates approval requests and records the owner's decisions."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import ApprovalDecision, ApprovalRequest, Project, Task
from database.models.enums import PROJECT_CLOSED, ApprovalKind, ApprovalStatus, MessageType, Priority
from monitoring.events import emit


class ApprovalError(ValueError):
    pass


def action_hash(action: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(action, sort_keys=True, default=str).encode()).hexdigest()


def request_approval(
    session: Session, project: Project, task: Task | None, *, kind: ApprovalKind, requested_by: str,
    title: str, explanation: str, action: dict[str, Any],
) -> ApprovalRequest:  # fmt: skip
    digest = action_hash(action)
    existing = session.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.project_id == project.id,
            ApprovalRequest.task_id == (task.id if task else None),
            ApprovalRequest.kind == kind,
            ApprovalRequest.action_hash == digest,
            ApprovalRequest.status == ApprovalStatus.PENDING,
        )
    )
    if existing:
        return existing
    from backend.tasks.service import send_message

    request = ApprovalRequest(
        project_id=project.id, task_id=task.id if task else None, kind=kind, requested_by=requested_by,
        title=title[:240], explanation=explanation, action=action, action_hash=digest,
    )  # fmt: skip
    session.add(request)
    session.flush()
    send_message(
        session, project, sender="manager", receiver="owner", task=task, priority=Priority.HIGH,
        message_type=MessageType.ESCALATION if kind == ApprovalKind.ESCALATION
        else MessageType.CLARIFICATION_REQUIRED if kind == ApprovalKind.CLARIFICATION
        else MessageType.HUMAN_APPROVAL_REQUIRED,
        content={"approval_id": str(request.id), "title": title},
    )  # fmt: skip
    emit(
        session, "task.escalated" if kind == ApprovalKind.ESCALATION else "approval.requested", actor=requested_by,
        summary=title, project=project, task_id=task.id if task else None, data={"approval_id": str(request.id), "kind": kind},
    )  # fmt: skip
    return request


def latest_for_action(
    session: Session, project_id: uuid.UUID, task_id: uuid.UUID | None, action: dict[str, Any]
) -> ApprovalRequest | None:
    return session.scalar(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.project_id == project_id,
            ApprovalRequest.task_id == task_id,
            ApprovalRequest.action_hash == action_hash(action),
        )
        .order_by(ApprovalRequest.created_at.desc())
        .limit(1)
    )


def last_comment(session: Session, request_id: uuid.UUID) -> str:
    return (
        session.scalar(
            select(ApprovalDecision.comment)
            .where(ApprovalDecision.request_id == request_id)
            .order_by(ApprovalDecision.created_at.desc())
            .limit(1)
        )
        or ""
    )


def decide(
    session: Session,
    request_id: uuid.UUID,
    user_id: uuid.UUID,
    decision: ApprovalStatus,
    comment: str,
    seen_hash: str,
) -> ApprovalRequest:
    """Record a decision and let the waiting work continue. `seen_hash` proves what the owner was looking at."""
    request = session.scalar(
        select(ApprovalRequest)
        .join(Project, Project.id == ApprovalRequest.project_id)
        .where(ApprovalRequest.id == request_id, Project.owner_id == user_id)
        .with_for_update(of=ApprovalRequest)
    )
    if not request:
        raise ApprovalError("This approval request does not exist.")
    if request.status != ApprovalStatus.PENDING:
        raise ApprovalError(f"This request was already {request.status.replace('_', ' ')}.")
    if request.action_hash != seen_hash:
        raise ApprovalError("The action changed after it was shown. Reload the page and look again.")
    if decision not in (ApprovalStatus.APPROVED, ApprovalStatus.REJECTED, ApprovalStatus.CHANGES_REQUESTED):
        raise ApprovalError("That is not a possible decision.")
    needs_words = decision == ApprovalStatus.CHANGES_REQUESTED or (
        request.kind == ApprovalKind.CLARIFICATION and decision == ApprovalStatus.APPROVED
    )
    if needs_words and not comment.strip():
        raise ApprovalError("Please say what you want, so that the agents can act on it.")

    project = session.get_one(Project, request.project_id, with_for_update=True)
    if project.status in PROJECT_CLOSED:
        raise ApprovalError("This project is closed.")
    request.status = decision
    session.add(
        ApprovalDecision(
            request_id=request.id,
            user_id=user_id,
            decision=decision,
            comment=comment.strip(),
            action_hash=request.action_hash,
        )
    )
    if request.kind == ApprovalKind.BUDGET and decision == ApprovalStatus.APPROVED:
        project.budget_usd = max(project.budget_usd, float(request.action["new_budget_usd"]))
    if request.kind == ApprovalKind.BUDGET and decision != ApprovalStatus.APPROVED:
        from backend.projects.service import pause_project

        pause_project(session, project, reason="the spending limit was reached and not raised")
    if request.task_id:
        session.get_one(Task, request.task_id).resume_ready = True
    else:
        project.needs_advance = True
    emit(
        session, "approval.decided", actor="owner", summary=f"{decision.replace('_', ' ')}: {request.title}",
        project=project, task_id=request.task_id, data={"approval_id": str(request.id), "decision": decision},
    )  # fmt: skip
    return request
