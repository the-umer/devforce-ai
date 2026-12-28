"""Drives real workflows: real database, real sandbox, real git. Only the model's answers are scripted."""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sqlalchemy import select

from agents.llm.registry import get_provider
from agents.seed import seed_agents
from backend.approvals.service import decide
from backend.config import get_settings
from backend.projects.service import create_project
from database.models import ApprovalRequest, Project, Task, User
from database.models.enums import ApprovalStatus, WorkflowType
from database.session import session_scope
from orchestration.worker import Worker

SCENARIOS = Path(__file__).parent.parent / "scenarios"


def use_scenario(monkeypatch, tmp_path: Path, scenario: str) -> None:
    monkeypatch.setattr(get_settings(), "scripted_scenario", SCENARIOS / scenario)
    monkeypatch.setattr(get_settings(), "workspace_root", tmp_path / "workspaces")
    monkeypatch.setattr(get_settings(), "import_root", tmp_path / "imports")
    (tmp_path / "imports").mkdir(exist_ok=True)
    get_provider.cache_clear()


def make_owner() -> uuid.UUID:
    with session_scope() as session:
        seed_agents(session)
        user = User(email=f"{uuid.uuid4().hex}@example.com", display_name="Owner", password_hash="-")
        session.add(user)
        session.flush()
        return user.id


def start(owner: uuid.UUID, name: str, request: str, workflow=WorkflowType.NEW_APP, **options) -> uuid.UUID:
    with session_scope() as session:
        return create_project(session, owner, name=name, request=request, workflow=workflow, **options).id


def drive(worker: Worker, seconds: float = 600, threads: int = 3) -> None:
    """Run until nothing is left that can run without the owner."""
    end = time.monotonic() + seconds

    def loop(_: int) -> None:
        idle = 0
        while idle < 3:
            if time.monotonic() > end:
                raise TimeoutError("the workflow did not come to rest")
            idle = 0 if worker.run_once() else idle + 1
            if idle:
                with worker._lock:
                    busy = bool(worker._held)
                idle = 1 if busy else idle
                time.sleep(0.3)

    with ThreadPoolExecutor(threads) as pool:
        list(pool.map(loop, range(threads)))


def pending(project_id: uuid.UUID) -> list[ApprovalRequest]:
    with session_scope() as session:
        return list(
            session.scalars(
                select(ApprovalRequest).where(
                    ApprovalRequest.project_id == project_id, ApprovalRequest.status == ApprovalStatus.PENDING
                )
            )
        )


def answer(
    owner: uuid.UUID, request: ApprovalRequest, decision=ApprovalStatus.APPROVED, comment: str = ""
) -> None:
    with session_scope() as session:
        decide(session, request.id, owner, decision, comment, request.action_hash)


def project(project_id: uuid.UUID) -> Project:
    with session_scope() as session:
        return session.get_one(Project, project_id)


def tasks(project_id: uuid.UUID) -> dict[str, Task]:
    with session_scope() as session:
        return {t.key: t for t in session.scalars(select(Task).where(Task.project_id == project_id))}
