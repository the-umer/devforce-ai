from __future__ import annotations

import tempfile
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from starlette.background import BackgroundTask

from backend.api.deps import Db, Owner, own_project
from backend.api.schemas import (
    MemoryOut,
    MilestoneOut,
    ProjectDetail,
    ProjectOut,
    RequirementOut,
)
from backend.config import get_settings
from backend.integrations.github import GithubError, publish_pull_request, repository_info
from backend.projects.service import (
    ProjectError,
    cancel_project,
    create_project,
    pause_project,
    resume_project,
)
from backend.signals import wake
from database.models import (
    AgentExecutionLog,
    ApprovalRequest,
    GithubRepository,
    Project,
    ProjectMemory,
    ProjectMilestone,
    ProjectRequirement,
    Task,
)
from database.models.enums import ApprovalStatus, ProjectStatus, TaskStatus, WorkflowType
from memory.retrieval.store import search
from tools.git.repository import INTEGRATION, MAIN, ProjectRepo

router = APIRouter(prefix="/projects", tags=["projects"])


class Source(BaseModel):
    type: Literal["folder", "github"]
    path: str = Field(default="", max_length=300)
    full_name: str = Field(default="", max_length=200)
    branch: str = Field(default="", max_length=120, pattern=r"^[A-Za-z0-9._/]*[A-Za-z0-9._/-]*$")


class NewProject(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    request: str = Field(min_length=10, max_length=40_000)
    workflow: WorkflowType = WorkflowType.NEW_APP
    source: Source | None = None
    budget_usd: float | None = Field(default=None, gt=0, le=10_000)
    require_plan_approval: bool | None = None
    max_parallel_tasks: int | None = Field(default=None, ge=1, le=8)
    max_attempts: int | None = Field(default=None, ge=1, le=10)


def _summaries(session, projects: list[Project], kind: type[ProjectOut] = ProjectOut) -> list[Any]:
    ids = [p.id for p in projects]
    done = func.count().filter(Task.status == TaskStatus.COMPLETED)
    counts = {
        row[0]: row[1:]
        for row in session.execute(
            select(Task.project_id, func.count(), done)
            .where(Task.project_id.in_(ids))
            .group_by(Task.project_id)
        )
    }
    waiting = dict(
        session.execute(
            select(ApprovalRequest.project_id, func.count())
            .where(ApprovalRequest.project_id.in_(ids), ApprovalRequest.status == ApprovalStatus.PENDING)
            .group_by(ApprovalRequest.project_id)
        ).all()
    )
    log = AgentExecutionLog
    costs = {
        row[0]: row[1:]
        for row in session.execute(
            select(log.project_id, func.sum(log.cost_usd), func.bool_or(log.provider == "scripted"))
            .where(log.project_id.in_(ids))
            .group_by(log.project_id)
        )
    }
    result = []
    for project in projects:
        out = kind.model_validate(project)
        out.tasks_total, out.tasks_completed = counts.get(project.id, (0, 0))
        out.pending_approvals = waiting.get(project.id, 0)
        cost, scripted = costs.get(project.id, (0, False))
        out.cost_usd, out.scripted = float(cost or 0), bool(scripted)
        result.append(out)
    return result


def _detail(session, project: Project) -> ProjectDetail:
    (out,) = _summaries(session, [project], ProjectDetail)

    def of(model, order):
        return session.scalars(select(model).where(model.project_id == project.id).order_by(order))

    out.milestones = [MilestoneOut.model_validate(m) for m in of(ProjectMilestone, ProjectMilestone.position)]
    out.requirements = [
        RequirementOut.model_validate(r) for r in of(ProjectRequirement, ProjectRequirement.key)
    ]
    if repository := session.scalar(
        select(GithubRepository).where(GithubRepository.project_id == project.id)
    ):
        out.repository, out.pull_request_url = repository.full_name, repository.pull_request_url
    return out


@router.get("")
def list_projects(session: Db, user: Owner) -> list[ProjectOut]:
    projects = session.scalars(
        select(Project).where(Project.owner_id == user.id).order_by(Project.created_at.desc())
    ).all()
    return _summaries(session, list(projects))


@router.post("", status_code=201)
def new_project(data: NewProject, session: Db, user: Owner) -> ProjectDetail:
    options = data.model_dump(exclude={"source", "workflow"})
    if options["require_plan_approval"] is None:
        options["require_plan_approval"] = user.settings.get("default_require_plan_approval", True)
    if options["budget_usd"] is None:
        options["budget_usd"] = user.settings.get("default_budget_usd")
    try:
        if data.source and data.source.type == "github":
            repository_info(data.source.full_name)
        project = create_project(
            session,
            user.id,
            workflow=data.workflow,
            source=data.source.model_dump() if data.source else None,
            **options,
        )
    except (ProjectError, GithubError) as error:
        raise HTTPException(400, str(error)) from None
    session.commit()
    wake()
    return _detail(session, project)


@router.get("/import-folders")
def import_folders(user: Owner) -> list[str]:
    root = get_settings().import_root
    return (
        sorted(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
        if root.is_dir()
        else []
    )


@router.get("/{project_id}")
def read_project(project_id: uuid.UUID, session: Db, user: Owner) -> ProjectDetail:
    return _detail(session, own_project(session, user, project_id))


@router.post("/{project_id}/{action}")
def control_project(
    project_id: uuid.UUID, action: Literal["pause", "resume", "cancel"], session: Db, user: Owner
) -> ProjectDetail:
    project = own_project(session, user, project_id, lock=True)
    try:
        {"pause": pause_project, "resume": resume_project, "cancel": cancel_project}[action](session, project)
    except ProjectError as error:
        raise HTTPException(409, str(error)) from None
    session.commit()
    wake()
    return _detail(session, project)


class Budget(BaseModel):
    budget_usd: float = Field(gt=0, le=10_000)


@router.patch("/{project_id}")
def change_budget(project_id: uuid.UUID, data: Budget, session: Db, user: Owner) -> ProjectDetail:
    project = own_project(session, user, project_id, lock=True)
    project.budget_usd = data.budget_usd
    session.flush()
    return _detail(session, project)


# A path of its own, because publishing leaves this machine: it only happens on the owner's click.
@router.post("/{project_id}/github/pull-request")
def open_pull_request(project_id: uuid.UUID, session: Db, user: Owner) -> dict[str, Any]:
    project = own_project(session, user, project_id, lock=True)
    try:
        row = publish_pull_request(session, project)
    except GithubError as error:
        raise HTTPException(409, str(error)) from None
    return {"number": row.pull_request_number, "url": row.pull_request_url}


# --- Files ---------------------------------------------------------------------------


def _repo(project: Project) -> ProjectRepo:
    repo = ProjectRepo.for_project(project.id)
    if not repo.bare.is_dir():
        raise HTTPException(409, "The project has no files yet.")
    return repo


def _branch(project: Project) -> str:
    return MAIN if project.status == ProjectStatus.COMPLETED else INTEGRATION


@router.get("/{project_id}/files")
def list_files(project_id: uuid.UUID, session: Db, user: Owner) -> list[str]:
    project = own_project(session, user, project_id)
    return _repo(project).files(_branch(project))


@router.get("/{project_id}/file")
def read_file(project_id: uuid.UUID, session: Db, user: Owner, path: str = Query(max_length=500)) -> Response:
    project = own_project(session, user, project_id)
    content = _repo(project).read(_branch(project), str(PurePosixPath(path)))
    if content is None:
        raise HTTPException(404, "This file does not exist.")
    # Always plain text: generated pages must not run with the dashboard's rights.
    return Response(
        content[:1_000_000],
        media_type="text/plain; charset=utf-8",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/{project_id}/diff")
def read_diff(project_id: uuid.UUID, session: Db, user: Owner) -> Response:
    """Everything that would be merged into main."""
    project = own_project(session, user, project_id)
    return Response(_repo(project).branch_diff()[:2_000_000], media_type="text/plain; charset=utf-8")


@router.get("/{project_id}/download")
def download(project_id: uuid.UUID, session: Db, user: Owner) -> FileResponse:
    project = own_project(session, user, project_id)
    repo = _repo(project)
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as handle:
        target = Path(handle.name)
    repo.archive(target, _branch(project))
    name = "".join(c if c.isalnum() else "-" for c in project.name.lower()).strip("-") or "project"
    return FileResponse(
        target, filename=f"{name}.zip", media_type="application/zip", background=BackgroundTask(target.unlink)
    )


@router.get("/{project_id}/memory")
def project_memory(
    project_id: uuid.UUID, session: Db, user: Owner, query: str = Query(default="", max_length=300)
) -> list[MemoryOut]:
    project = own_project(session, user, project_id)
    if query.strip():
        rows = search(session, user.id, project.id, query, 20)
    else:
        rows = list(
            session.scalars(
                select(ProjectMemory)
                .where(ProjectMemory.project_id == project.id, ProjectMemory.owner_id == user.id)
                .order_by(ProjectMemory.kind, ProjectMemory.key)
                .limit(500)
            )
        )
    return [MemoryOut.model_validate(r) for r in rows]
