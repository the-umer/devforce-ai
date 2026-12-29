"""Numbers, agents, notifications, settings and the live event stream. Everything is counted from stored records."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update

from agents.llm.registry import ModelKind, model_ref
from agents.registry import AGENTS
from backend.api.deps import Db, Owner
from backend.api.schemas import AgentOut, EventOut, Metrics, NotificationOut
from backend.config import get_settings
from database.models import (
    Agent,
    AgentExecutionLog,
    AgentMemory,
    AgentPermission,
    AgentProfile,
    ApprovalRequest,
    Notification,
    Project,
    Task,
    TaskAssignment,
)
from database.models.base import utcnow
from database.models.enums import (
    PROJECT_CLOSED,
    AgentKey,
    ApprovalStatus,
    ProjectStatus,
    TaskOutcome,
    TaskStatus,
)
from database.session import session_scope
from monitoring.events import emit, latest_cursor, read_events

router = APIRouter(tags=["overview"])


@router.get("/metrics")
def metrics(session: Db, user: Owner) -> Metrics:
    mine = Project.owner_id == user.id
    count = func.count()
    projects = session.execute(
        select(
            count,
            count.filter(Project.status.not_in(PROJECT_CLOSED)),
            count.filter(Project.status == ProjectStatus.COMPLETED),
        ).where(mine)
    ).one()
    seconds = func.extract("epoch", Task.completed_at - Task.started_at)
    tasks = session.execute(
        select(
            count.filter(Task.outcome == TaskOutcome.FAILED),
            func.count(Task.active_agent.distinct()).filter(Task.lease_expires_at > utcnow()),
            func.avg(seconds).filter(Task.status == TaskStatus.COMPLETED),
        ).join(Project, Project.id == Task.project_id).where(mine)
    ).one()  # fmt: skip
    log = AgentExecutionLog
    usage = session.execute(
        select(
            func.coalesce(func.sum(log.input_tokens + log.cache_read_tokens + log.cache_write_tokens), 0),
            func.coalesce(func.sum(log.output_tokens), 0), func.coalesce(func.sum(log.cost_usd), 0),
        ).join(Project, Project.id == log.project_id).where(mine)
    ).one()  # fmt: skip
    approvals = (
        select(count).select_from(ApprovalRequest).join(Project, Project.id == ApprovalRequest.project_id)
    )
    assignments = (
        select(count)
        .select_from(TaskAssignment)
        .join(Task, Task.id == TaskAssignment.task_id)
        .join(Project, Project.id == Task.project_id)
    )
    return Metrics(
        projects_total=projects[0], projects_active=projects[1], projects_completed=projects[2], tasks_failed=tasks[0],
        pending_approvals=session.scalar(approvals.where(mine, ApprovalRequest.status == ApprovalStatus.PENDING)) or 0,
        active_agents=tasks[1], completed_assignments=session.scalar(assignments.where(mine, TaskAssignment.outcome == "completed")) or 0,
        average_task_seconds=float(tasks[2]) if tasks[2] is not None else None,
        input_tokens=int(usage[0]), output_tokens=int(usage[1]), cost_usd=float(usage[2]),
    )  # fmt: skip


# --- Agents ----------------------------------------------------------------------------


@router.get("/agents")
def list_agents(session: Db, user: Owner) -> list[AgentOut]:
    mine = Project.owner_id == user.id
    rows = {a.key: a for a in session.scalars(select(Agent))}
    profiles = {
        p.agent_id: p for p in session.scalars(select(AgentProfile).where(AgentProfile.owner_id == user.id))
    }
    permissions = {(p.agent_id, p.tool): p.allowed for p in session.scalars(select(AgentPermission))}
    working: dict[str, list[dict[str, Any]]] = {}
    running = (
        select(Task.active_agent, Task.id, Task.key, Task.title, Project.name)
        .join(Project, Project.id == Task.project_id)
        .where(mine, Task.active_agent.is_not(None), Task.lease_expires_at > utcnow())
    )
    for agent, task_id, key, title, project in session.execute(running):
        working.setdefault(str(agent), []).append(
            {"task_id": str(task_id), "key": key, "title": title, "project": project}
        )
    length = func.extract("epoch", TaskAssignment.ended_at - TaskAssignment.created_at)
    done = {
        row[0]: row[1:]
        for row in session.execute(
            select(TaskAssignment.agent_key, func.count(), func.avg(length))
            .join(Task, Task.id == TaskAssignment.task_id).join(Project, Project.id == Task.project_id)
            .where(mine, TaskAssignment.outcome == "completed").group_by(TaskAssignment.agent_key)
        )
    }  # fmt: skip
    costs = dict(
        session.execute(
            select(AgentExecutionLog.agent_key, func.sum(AgentExecutionLog.cost_usd))
            .join(Project, Project.id == AgentExecutionLog.project_id).where(mine).group_by(AgentExecutionLog.agent_key)
        ).all()
    )  # fmt: skip
    lessons: dict[str, list[str]] = {}
    for memory in session.scalars(
        select(AgentMemory)
        .where(AgentMemory.owner_id == user.id)
        .order_by(AgentMemory.created_at.desc())
        .limit(200)
    ):
        lessons.setdefault(memory.agent_key, []).append(memory.content)
    result = []
    for key, definition in AGENTS.items():
        row = rows[key]
        completed, average = done.get(key, (0, None))
        result.append(
            AgentOut(
                key=key, role=definition.role, description=definition.description,
                display_name=profiles[row.id].display_name if row.id in profiles else definition.role,
                model=model_ref(definition.model_kind),
                tools=[{"name": t, "allowed": permissions.get((row.id, t), True)} for t in definition.tools],
                write_paths=list(definition.write_paths), working_on=working.get(key, []), completed_assignments=completed,
                average_seconds=float(average) if average is not None else None, cost_usd=float(costs.get(key) or 0),
                lessons=lessons.get(key, [])[:5],
            )
        )  # fmt: skip
    return result


class AgentChange(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    # Tools can be switched off, and on again. Nothing beyond the agent's definition can be added.
    tools: dict[str, bool] = {}


@router.patch("/agents/{key}")
def change_agent(key: AgentKey, data: AgentChange, session: Db, user: Owner) -> dict[str, str]:
    agent = session.scalars(select(Agent).where(Agent.key == key)).one()
    if data.display_name:
        profile = session.scalar(
            select(AgentProfile).where(AgentProfile.agent_id == agent.id, AgentProfile.owner_id == user.id)
        )
        if not profile:
            profile = AgentProfile(agent_id=agent.id, owner_id=user.id)
            session.add(profile)
        profile.display_name = data.display_name
    for tool, allowed in data.tools.items():
        if tool not in AGENTS[key].tools:
            raise HTTPException(400, f"The {AGENTS[key].role} has no tool called '{tool}'.")
        session.execute(
            update(AgentPermission)
            .where(AgentPermission.agent_id == agent.id, AgentPermission.tool == tool)
            .values(allowed=allowed)
        )
        emit(
            session,
            "permission.changed",
            actor="owner",
            owner_id=user.id,
            summary=f"{key}: {tool} {'allowed' if allowed else 'switched off'}",
        )
    return {"key": key}


# --- Notifications and system state --------------------------------------------------------


@router.get("/notifications")
def notifications(session: Db, user: Owner) -> list[NotificationOut]:
    rows = session.scalars(
        select(Notification)
        .where(Notification.user_id == user.id)
        .order_by(Notification.created_at.desc())
        .limit(50)
    )
    return [NotificationOut.model_validate(n) for n in rows]


@router.post("/notifications/read", status_code=204)
def mark_read(session: Db, user: Owner) -> None:
    session.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=utcnow())
    )


@router.get("/system")
def system(user: Owner) -> dict[str, Any]:
    """What is configured and reachable. Secrets are only reported as present or absent."""
    settings = get_settings()
    present = lambda secret: bool(secret and secret.get_secret_value())  # noqa: E731

    def reachable(url: str) -> bool:
        try:
            return httpx.get(url, timeout=2).status_code < 500
        except httpx.HTTPError:
            return False

    return {
        "models": {kind.value: model_ref(kind) for kind in ModelKind},
        "scripted": bool(settings.scripted_scenario),
        "anthropic_key": present(settings.anthropic_api_key),
        "openai_key": present(settings.openai_api_key),
        "google_key": present(settings.google_api_key),
        "openrouter_key": present(settings.openrouter_api_key),
        "nvidia_key": present(settings.nvidia_api_key),
        "github_token": present(settings.github_token),
        "sandbox": reachable(f"{settings.runner_url}/health"),
        "vector_search": bool(settings.qdrant_url) and reachable(f"{settings.qdrant_url}/healthz"),
        "limits": {
            "project_budget_usd": settings.project_budget_usd, "task_max_attempts": settings.task_max_attempts,
            "project_max_parallel_tasks": settings.project_max_parallel_tasks, "agent_max_steps": settings.agent_max_steps,
        },
    }  # fmt: skip


# --- Live events ---------------------------------------------------------------------------


def _cursor(value: str | None) -> tuple[int, int] | None:
    try:
        xid, _, last = (value or "").partition("-")
        return int(xid), int(last)
    except ValueError:
        return None


def _new_events(owner_id: uuid.UUID, cursor: tuple[int, int]) -> list[tuple[tuple[int, int], str]]:
    with session_scope() as session:
        return [
            ((e.xid, e.id), EventOut.model_validate(e).model_dump_json())
            for e in read_events(session, owner_id, cursor)
        ]


@router.get("/events")
async def events(
    request: Request, user: Owner, last_event_id: Annotated[str | None, Header()] = None
) -> StreamingResponse:
    """Server-sent events. A browser that reconnects continues after the last event it received."""

    async def stream():
        cursor = _cursor(last_event_id) or await run_in_threadpool(_latest)
        yield f"id: {cursor[0]}-{cursor[1]}\nevent: ready\ndata: {json.dumps({'ok': True})}\n\n"
        quiet_since = time.monotonic()
        # The browser reconnects by itself, which also checks the session again.
        end = quiet_since + 600
        while time.monotonic() < end and not await request.is_disconnected():
            for cursor, data in await run_in_threadpool(_new_events, user.id, cursor):  # noqa: B020
                yield f"id: {cursor[0]}-{cursor[1]}\ndata: {data}\n\n"
                quiet_since = time.monotonic()
            if time.monotonic() - quiet_since > 15:
                yield ": still here\n\n"
                quiet_since = time.monotonic()
            await asyncio.sleep(1)

    headers = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)


def _latest() -> tuple[int, int]:
    with session_scope() as session:
        return latest_cursor(session)
