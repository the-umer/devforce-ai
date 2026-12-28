"""Tasks, approvals, messages, reviews and test reports."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from backend.api.deps import Db, Owner, own_project, own_task
from backend.api.schemas import (
    ApprovalOut,
    AssignmentOut,
    EventOut,
    MessageOut,
    ReviewOut,
    TaskDetail,
    TaskOut,
    TestReportDetail,
    TestReportOut,
)
from backend.approvals.service import ApprovalError, decide
from backend.signals import wake
from backend.tasks.service import (
    TaskError,
    cancel_task,
    pause_task,
    reassign_task,
    restart_task,
    resume_task,
)
from database.models import (
    AgentExecutionLog,
    AgentMessage,
    ApprovalDecision,
    ApprovalRequest,
    AuditLog,
    CodeReviewReport,
    Project,
    Task,
    TaskAssignment,
    TaskDependency,
    TestReport,
)
from database.models.enums import PROJECT_CLOSED, AgentKey, ApprovalStatus, TaskOutcome

router = APIRouter(tags=["work"])
ProjectFilter = Annotated[uuid.UUID | None, Query()]
Limit = Annotated[int, Query(ge=1, le=500)]


def _scoped(session, user, model, project_id):
    """Rows of `model` that belong to this owner, with the project's name."""
    query = (
        select(model, Project.name)
        .join(Project, Project.id == model.project_id)
        .where(Project.owner_id == user.id)
    )
    if project_id:
        own_project(session, user, project_id)
        query = query.where(model.project_id == project_id)
    return query


# --- Tasks ---------------------------------------------------------------------------


def _with_dependencies(session, rows, kind: type[TaskOut] = TaskOut) -> list[Any]:
    needs: dict[uuid.UUID, list[str]] = defaultdict(list)
    ids = [task.id for task, _ in rows]
    links = select(TaskDependency.task_id, Task.key).join(Task, Task.id == TaskDependency.depends_on_id)
    for task_id, key in session.execute(links.where(TaskDependency.task_id.in_(ids)).order_by(Task.key)):
        needs[task_id].append(key)
    result = []
    for task, name in rows:
        out = kind.model_validate(task)
        out.project_name, out.dependencies = name, needs[task.id]
        result.append(out)
    return result


@router.get("/tasks")
def list_tasks(session: Db, user: Owner, project_id: ProjectFilter = None) -> list[TaskOut]:
    query = _scoped(session, user, Task, project_id).order_by(Task.created_at.desc(), Task.key).limit(500)
    return _with_dependencies(session, session.execute(query).all())


def _task_detail(session, project: Project, task: Task) -> TaskDetail:
    (out,) = _with_dependencies(session, [(task, project.name)], TaskDetail)
    out.checks = task.result.get("checks", {})
    out.report = {k: task.result[k] for k in ("work", "testing", "security") if k in task.result}
    out.assignments = [
        AssignmentOut.model_validate(a)
        for a in session.scalars(
            select(TaskAssignment)
            .where(TaskAssignment.task_id == task.id)
            .order_by(TaskAssignment.created_at)
        )
    ]
    out.cost_usd = float(
        session.scalar(
            select(func.coalesce(func.sum(AgentExecutionLog.cost_usd), 0)).where(
                AgentExecutionLog.task_id == task.id
            )
        )
    )
    return out


@router.get("/tasks/{task_id}")
def read_task(task_id: uuid.UUID, session: Db, user: Owner) -> TaskDetail:
    return _task_detail(session, *own_task(session, user, task_id))


@router.get("/tasks/{task_id}/steps")
def task_steps(
    task_id: uuid.UUID, session: Db, user: Owner, after: int = 0, limit: Limit = 200
) -> list[dict[str, Any]]:
    """What the agents did, step by step. File contents are shortened."""
    own_task(session, user, task_id)
    log = AgentExecutionLog
    rows = session.scalars(
        select(log).where(log.task_id == task_id, log.id > after).order_by(log.id).limit(limit)
    )
    return [_step(row) for row in rows]


def _step(row: AgentExecutionLog) -> dict[str, Any]:
    message = row.message
    short = lambda text: text if len(text) <= 4000 else text[:4000] + "\n..."  # noqa: E731
    step: dict[str, Any] = {
        "id": row.id, "run_id": row.run_id, "agent_key": row.agent_key, "kind": row.kind, "created_at": row.created_at,
        "model": row.model, "provider": row.provider, "output_tokens": row.output_tokens, "cost_usd": row.cost_usd,
        "text": short(message.get("text", "")),
    }  # fmt: skip
    step["calls"] = [
        {
            "id": c["id"],
            "name": c["name"],
            "input": {k: short(v) if isinstance(v, str) else v for k, v in c["input"].items()}
            if isinstance(c["input"], dict)
            else c["input"],
        }
        for c in message.get("tool_calls", [])
    ]
    step["results"] = [{**r, "content": short(r["content"])} for r in message.get("results", [])]
    return step


class TaskChange(BaseModel):
    requires_approval: bool | None = None
    deadline: datetime | None = None


@router.patch("/tasks/{task_id}")
def change_task(task_id: uuid.UUID, data: TaskChange, session: Db, user: Owner) -> TaskDetail:
    project, task = own_task(session, user, task_id, lock=True)
    for name, value in data.model_dump(exclude_unset=True).items():
        if name == "requires_approval" and value is None:
            continue
        setattr(task, name, value)
    session.flush()
    return _task_detail(session, project, task)


class Reassign(BaseModel):
    agent: AgentKey


class Retry(BaseModel):
    instructions: str = Field(default="", max_length=4000)


def _changed(session, project: Project, task: Task) -> TaskDetail:
    session.commit()
    wake()
    return _task_detail(session, project, task)


@router.post("/tasks/{task_id}/reassign")
def reassign(task_id: uuid.UUID, data: Reassign, session: Db, user: Owner) -> TaskDetail:
    project, task = own_task(session, user, task_id, lock=True)
    try:
        reassign_task(session, project, task, data.agent)
    except TaskError as error:
        raise HTTPException(409, str(error)) from None
    return _changed(session, project, task)


@router.post("/tasks/{task_id}/retry")
def retry(task_id: uuid.UUID, data: Retry, session: Db, user: Owner) -> TaskDetail:
    project, task = own_task(session, user, task_id, lock=True)
    if project.status in PROJECT_CLOSED or task.outcome not in (TaskOutcome.FAILED, TaskOutcome.CANCELLED):
        raise HTTPException(409, "Only a task that was given up in an open project can be retried.")
    if task.key in project.plan.get("without", []):
        raise HTTPException(409, "You chose to continue without this task.")
    restart_task(session, project, task, actor="owner", instructions=data.instructions)
    # A question such as "continue without this task?" is settled by the retry.
    for request in session.scalars(
        select(ApprovalRequest).where(
            ApprovalRequest.project_id == project.id, ApprovalRequest.task_id.is_(None),
            ApprovalRequest.kind == "escalation", ApprovalRequest.status == ApprovalStatus.PENDING,
        )
    ):  # fmt: skip
        request.status = ApprovalStatus.WITHDRAWN
    project.needs_advance = True
    return _changed(session, project, task)


@router.post("/tasks/{task_id}/{action}")
def control_task(
    task_id: uuid.UUID, action: Literal["pause", "resume", "cancel"], session: Db, user: Owner
) -> TaskDetail:
    project, task = own_task(session, user, task_id, lock=True)
    try:
        {"pause": pause_task, "resume": resume_task, "cancel": cancel_task}[action](session, project, task)
    except TaskError as error:
        raise HTTPException(409, str(error)) from None
    return _changed(session, project, task)


# --- Approvals -------------------------------------------------------------------------


@router.get("/approvals")
def list_approvals(
    session: Db,
    user: Owner,
    project_id: ProjectFilter = None,
    status: ApprovalStatus | None = None,
    limit: Limit = 100,
) -> list[ApprovalOut]:
    query = _scoped(session, user, ApprovalRequest, project_id)
    if status:
        query = query.where(ApprovalRequest.status == status)
    rows = session.execute(query.order_by(ApprovalRequest.created_at.desc()).limit(limit)).all()
    ids = [r.id for r, _ in rows]
    decisions = {
        d.request_id: d
        for d in session.scalars(select(ApprovalDecision).where(ApprovalDecision.request_id.in_(ids)))
    }
    result = []
    for request, name in rows:
        out = ApprovalOut.model_validate(request)
        out.project_name = name
        if made := decisions.get(request.id):
            out.decided_at, out.comment = made.created_at, made.comment
        result.append(out)
    return result


class Decision(BaseModel):
    decision: Literal["approved", "rejected", "changes_requested"]
    comment: str = Field(default="", max_length=8000)
    # The hash of the action that was on the screen.
    action_hash: str = Field(min_length=64, max_length=64)


@router.post("/approvals/{request_id}/decision")
def decide_approval(request_id: uuid.UUID, data: Decision, session: Db, user: Owner) -> dict[str, str]:
    try:
        request = decide(
            session, request_id, user.id, ApprovalStatus(data.decision), data.comment, data.action_hash
        )
    except ApprovalError as error:
        raise HTTPException(409, str(error)) from None
    session.commit()
    wake()
    return {"status": request.status}


# --- Records ---------------------------------------------------------------------------


@router.get("/messages")
def list_messages(
    session: Db,
    user: Owner,
    project_id: ProjectFilter = None,
    task_id: uuid.UUID | None = None,
    limit: Limit = 200,
) -> list[MessageOut]:
    query = _scoped(session, user, AgentMessage, project_id)
    if task_id:
        query = query.where(AgentMessage.task_id == task_id)
    rows = session.execute(query.order_by(AgentMessage.timestamp.desc()).limit(limit)).all()
    return [MessageOut.model_validate(m) for m, _ in rows]


def _named(session, rows, kind):
    keys = {
        t.id: t
        for t in session.scalars(select(Task).where(Task.id.in_({r.task_id for r, _ in rows if r.task_id})))
    }
    result = []
    for row, name in rows:
        out = kind.model_validate(row)
        out.project_name = name
        if task := keys.get(row.task_id):
            out.task_key = task.key
            if hasattr(out, "task_title"):
                out.task_title = task.title
        result.append(out)
    return result


@router.get("/reviews")
def list_reviews(
    session: Db,
    user: Owner,
    project_id: ProjectFilter = None,
    task_id: uuid.UUID | None = None,
    limit: Limit = 100,
) -> list[ReviewOut]:
    query = _scoped(session, user, CodeReviewReport, project_id)
    if task_id:
        query = query.where(CodeReviewReport.task_id == task_id)
    return _named(
        session,
        session.execute(query.order_by(CodeReviewReport.created_at.desc()).limit(limit)).all(),
        ReviewOut,
    )


@router.get("/test-reports")
def list_test_reports(
    session: Db,
    user: Owner,
    project_id: ProjectFilter = None,
    task_id: uuid.UUID | None = None,
    limit: Limit = 100,
) -> list[TestReportOut]:
    query = _scoped(session, user, TestReport, project_id)
    if task_id:
        query = query.where(TestReport.task_id == task_id)
    return _named(
        session,
        session.execute(query.order_by(TestReport.created_at.desc()).limit(limit)).all(),
        TestReportOut,
    )


@router.get("/test-reports/{report_id}")
def read_test_report(report_id: uuid.UUID, session: Db, user: Owner) -> TestReportDetail:
    row = session.execute(_scoped(session, user, TestReport, None).where(TestReport.id == report_id)).first()
    if not row:
        raise HTTPException(404, "This report does not exist.")
    return _named(session, [row], TestReportDetail)[0]


@router.get("/activity")
def activity(
    session: Db, user: Owner, project_id: ProjectFilter = None, task_id: uuid.UUID | None = None, event: str = "",
    before: int | None = None, limit: Limit = 200,
) -> list[EventOut]:  # fmt: skip
    query = select(AuditLog).where(AuditLog.owner_id == user.id)
    if project_id:
        query = query.where(AuditLog.project_id == project_id)
    if task_id:
        query = query.where(AuditLog.task_id == task_id)
    if event:
        query = query.where(AuditLog.event.startswith(event, autoescape=True))
    if before:
        query = query.where(AuditLog.id < before)
    return [
        EventOut.model_validate(e) for e in session.scalars(query.order_by(AuditLog.id.desc()).limit(limit))
    ]
