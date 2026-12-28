"""Shared by both graphs: building an agent run and handling the ways it can end."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from agents.registry import AGENTS
from agents.runtime import AgentRun, RunOutcome, run_agent
from database.models import Project, Task
from database.models.enums import PROJECT_CLOSED, AgentKey, ProjectStatus
from sandbox.execution.client import SandboxClient
from tools.base import ToolContext, untrusted


class Stopped(Exception):
    """The owner paused or cancelled the work. The graph stays where it is."""


class RunFailed(Exception):
    """The agent did not produce a usable result."""


def guard(project: Project, task: Task | None = None) -> None:
    if project.status in PROJECT_CLOSED:
        raise Stopped("the project is closed")
    if project.status == ProjectStatus.PAUSED:
        raise Stopped("the project is paused")
    if task and task.outcome:
        raise Stopped(f"the task is {task.outcome}")
    if task and task.paused:
        raise Stopped("the task is paused")


def run(
    project: Project, task: Task | None, agent: str, purpose: str, message: str, *, run_id: str, root: Path,
    base_commit: str = "", write_paths: list[str] | None = None, output: type[BaseModel] | None = None,
    validate: Callable[[Any], list[str]] = lambda payload: [],
) -> RunOutcome:  # fmt: skip
    definition = AGENTS[AgentKey(agent)]
    context = ToolContext(
        owner_id=project.owner_id, project_id=project.id, task_id=task.id if task else None, task_key=task.key if task else "",
        attempt=task.attempt if task else 1, agent_key=agent, workflow=project.workflow, root=root, base_commit=base_commit,
        write_paths=write_paths or [], sandbox=SandboxClient(),
    )  # fmt: skip
    outcome = run_agent(
        AgentRun(run_id, definition, purpose, context, message, output or definition.output, validate)
    )
    if outcome.kind == "stopped":
        raise Stopped(outcome.reason)
    return outcome


def as_data(title: str, value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, indent=1, ensure_ascii=False)
    return f"## {title}\n{untrusted(title, text)}"


def project_and_task(session: Session, task_id: str, *, lock: bool = False) -> tuple[Project, Task]:
    task = session.get_one(Task, uuid.UUID(task_id), with_for_update=lock)
    return session.get_one(Project, task.project_id), task
