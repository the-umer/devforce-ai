"""Runs benchmark projects the way an owner would, and collects what the database recorded."""

from __future__ import annotations

import shutil
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from agents.runtime import spent
from agents.seed import seed_agents
from backend.approvals.service import decide
from backend.config import get_settings
from backend.projects.service import cancel_project, create_project, set_project_status
from backend.tasks.service import create_task
from database.models import (
    AgentExecutionLog,
    ApprovalDecision,
    ApprovalRequest,
    CodeReviewReport,
    Project,
    Task,
    TaskAssignment,
    User,
)
from database.models.base import utcnow
from database.models.enums import (
    PROJECT_CLOSED,
    AgentKey,
    ApprovalKind,
    ApprovalStatus,
    ProjectStatus,
    TaskOutcome,
    TaskPhase,
    WorkflowType,
)
from database.session import session_scope
from evaluation.grading import (
    Benchmark,
    ReviewCase,
    ReviewScore,
    build_frontend,
    matched_requirements,
    mutation_check,
    run_hidden_tests,
    score_review,
)
from monitoring.logging import get_logger
from orchestration.graphs.task_graph import ask_reviewer
from orchestration.nodes.running import Stopped, as_data
from sandbox.execution.client import SandboxClient
from tools.git.repository import MAIN, ProjectRepo, git

log = get_logger("evaluation")
OWNER = "evaluation@devforce.invalid"
# What the stand-in owner accepts without looking. Everything else is refused.
_HARMLESS_TOOLS = {"delete_file", "write_file", "edit_file"}
_EXPECTED = {ApprovalKind.PLAN, ApprovalKind.SIGNOFF}


@dataclass
class ProjectResult:
    """Raw counts of one project. The measures are computed from these."""

    benchmark: str
    type: str
    project_id: str
    status: str
    error: str = ""
    seconds: float = 0
    cost_usd: float = 0
    models: list[str] = field(default_factory=list)
    tasks: int = 0
    tasks_succeeded: int = 0
    tasks_with_setback: int = 0
    tasks_recovered: int = 0
    tasks_debugged: int = 0
    tasks_debugged_successfully: int = 0
    interventions: list[str] = field(default_factory=list)
    requirements: dict[str, bool] = field(default_factory=dict)
    expected_agents: list[str] = field(default_factory=list)
    assigned_agents: list[str] = field(default_factory=list)
    security_findings: dict[str, int] = field(default_factory=dict)
    hidden_tests: dict[str, Any] = field(default_factory=dict)
    mutations: dict[str, Any] = field(default_factory=dict)
    frontend_builds: bool | None = None


def evaluation_owner() -> uuid.UUID:
    """A user without a usable password, so that these projects stay out of everyone's dashboard."""
    with session_scope() as session:
        seed_agents(session)
        user = session.scalar(select(User).where(User.email == OWNER))
        if not user:
            user = User(email=OWNER, display_name="Evaluation", password_hash="-")  # noqa: S106 - matches nothing
            session.add(user)
            session.flush()
        return user.id


# --- One project, from request to grade ---------------------------------------------


def run_benchmark(
    owner: uuid.UUID, benchmark: Benchmark, *, budget_usd: float, minutes: float
) -> ProjectResult:
    project_id = _create(owner, benchmark, budget_usd)
    log.info("benchmark_started", benchmark=benchmark.key, project=str(project_id))
    end = time.monotonic() + minutes * 60
    while True:
        with session_scope() as session:
            status = session.get_one(Project, project_id).status
        if status in PROJECT_CLOSED or status == ProjectStatus.PAUSED:
            break
        if time.monotonic() > end:
            with session_scope() as session:
                project = session.get_one(Project, project_id, with_for_update=True)
                if project.status not in PROJECT_CLOSED:
                    cancel_project(
                        session, project, actor="platform", reason=f"not finished in {minutes:g} minutes"
                    )
            break
        _decide_pending(owner, project_id)
        time.sleep(1)
    result = _collect(project_id, benchmark)
    _grade(project_id, benchmark, result)
    log.info("benchmark_finished", benchmark=benchmark.key, status=result.status, cost=result.cost_usd)
    return result


def _create(owner: uuid.UUID, benchmark: Benchmark, budget_usd: float) -> uuid.UUID:
    source = None
    if benchmark.repo:
        name = f"evaluation-{uuid.uuid4().hex[:8]}"
        target = get_settings().import_root.resolve() / name
        shutil.copytree(benchmark.repo, target, ignore=shutil.ignore_patterns("__pycache__"))
        source = {"type": "folder", "path": name}
    with session_scope() as session:
        return create_project(
            session, owner, name=benchmark.title, request=benchmark.request, workflow=benchmark.workflow,
            source=source, budget_usd=budget_usd,
        ).id  # fmt: skip


def _decide_pending(owner: uuid.UUID, project_id: uuid.UUID) -> None:
    with session_scope() as session:
        pending = session.scalars(
            select(ApprovalRequest).where(
                ApprovalRequest.project_id == project_id, ApprovalRequest.status == ApprovalStatus.PENDING
            )
        ).all()
        for request in pending:
            decision, comment = _answer(request)
            decide(session, request.id, owner, decision, comment, request.action_hash)


def _answer(request: ApprovalRequest) -> tuple[ApprovalStatus, str]:
    """The stand-in owner knows only the request, never helps, and never spends more."""
    if request.kind in _EXPECTED:
        return ApprovalStatus.APPROVED, ""
    if request.kind == ApprovalKind.CLARIFICATION:
        return ApprovalStatus.APPROVED, "The request says all I know. Choose what fits it best."
    if request.kind == ApprovalKind.ACTION and request.action.get("tool") in _HARMLESS_TOOLS:
        return ApprovalStatus.APPROVED, ""
    if "continue_without" in request.action:
        return ApprovalStatus.APPROVED, ""
    return ApprovalStatus.REJECTED, "Not during an evaluation."


# --- Collecting ---------------------------------------------------------------------


def _collect(project_id: uuid.UUID, benchmark: Benchmark) -> ProjectResult:
    with session_scope() as session:
        project = session.get_one(Project, project_id)
        tasks = list(session.scalars(select(Task).where(Task.project_id == project_id)))
        assignments: dict[uuid.UUID, set[str]] = {}
        for task_id, agent in session.execute(
            select(TaskAssignment.task_id, TaskAssignment.agent_key).where(
                TaskAssignment.task_id.in_([t.id for t in tasks])
            )
        ):
            assignments.setdefault(task_id, set()).add(agent)
        decisions = session.execute(
            select(ApprovalRequest.kind, ApprovalRequest.title)
            .join(ApprovalDecision, ApprovalDecision.request_id == ApprovalRequest.id)
            .where(ApprovalRequest.project_id == project_id, ApprovalRequest.kind.not_in(_EXPECTED))
            .order_by(ApprovalDecision.created_at)
        ).all()
        findings: dict[str, int] = {"critical": 0, "major": 0, "minor": 0}
        for reported in session.scalars(
            select(CodeReviewReport.findings).where(
                CodeReviewReport.project_id == project_id, CodeReviewReport.kind == "security"
            )
        ):
            for finding in reported:
                findings[finding["severity"]] += 1
        models = session.scalars(
            select(AgentExecutionLog.provider + ":" + AgentExecutionLog.model)
            .where(AgentExecutionLog.project_id == project_id, AgentExecutionLog.model.is_not(None))
            .distinct()
        ).all()
        # A setback: an attempt was rejected or failed. Recovered: the task succeeded all the same.
        setback = [t for t in tasks if t.attempt > 1 or t.outcome == TaskOutcome.FAILED]
        debugged = [
            t for t in tasks if AgentKey.DEBUGGER in assignments.get(t.id, set()) and t.phase != TaskPhase.PLANNING
        ]  # fmt: skip
        ended = project.completed_at or utcnow()
        return ProjectResult(
            benchmark=benchmark.key,
            type=benchmark.type,
            project_id=str(project_id),
            status=project.status,
            error=project.error or "",
            seconds=round((ended - project.created_at).total_seconds(), 1),
            cost_usd=round(spent(session, project_id), 4),
            models=sorted(m for m in models if m),
            tasks=len(tasks),
            tasks_succeeded=_succeeded(tasks),
            tasks_with_setback=len(setback),
            tasks_recovered=_succeeded(setback),
            tasks_debugged=len(debugged),
            tasks_debugged_successfully=_succeeded(debugged),
            interventions=[f"{kind}: {title}" for kind, title in decisions],
            requirements=matched_requirements(benchmark, project.spec),
            expected_agents=sorted(benchmark.expected_agents),
            assigned_agents=sorted({t.agent_key for t in tasks if t.phase == TaskPhase.IMPLEMENTATION}),
            security_findings=findings,
        )


def _succeeded(tasks: list[Task]) -> int:
    return sum(t.outcome == TaskOutcome.SUCCEEDED for t in tasks)


def _grade(project_id: uuid.UUID, benchmark: Benchmark, result: ProjectResult) -> None:
    """Grades what reached the main branch. A project that delivered nothing is graded as it stands: with nothing."""
    sandbox = SandboxClient()
    repo = ProjectRepo.for_project(project_id)
    with tempfile.TemporaryDirectory(prefix="devforce-result-") as folder:
        code = Path(folder) / "code"
        if repo.bare.is_dir():
            git(["clone", "--quiet", "--branch", MAIN, str(repo.bare), str(code)])
        else:
            code.mkdir()
        hidden = run_hidden_tests(sandbox, code, benchmark)
        result.hidden_tests = {
            "state": hidden.state,
            "passed": hidden.passed,
            "total": hidden.total,
            "failed": [c["name"] for c in hidden.cases if c["state"] == "failed"],
        }
        if hidden.total == 0:
            result.hidden_tests["output"] = hidden.output[-1500:]
        if benchmark.needs_frontend:
            result.frontend_builds = build_frontend(sandbox, code)[0]
        if result.status == ProjectStatus.COMPLETED:
            checked = mutation_check(sandbox, code)
            result.mutations = {
                "caught": checked.caught,
                "total": checked.total,
                "missed": checked.missed,
                "reason": checked.reason,
            }


# --- The reviewer on its own -----------------------------------------------------------


def run_review_cases(owner: uuid.UUID, cases: list[ReviewCase], *, budget_usd: float) -> dict[str, Any]:
    """Shows the real reviewer changes with a known defect, and one without."""
    with session_scope() as session:
        project = create_project(
            session, owner, name="Reviewer check", request="Review single changes.", workflow=WorkflowType.NEW_APP,
            budget_usd=budget_usd,
        )  # fmt: skip
        project.needs_advance = False  # nothing here is for the worker
        project.status = ProjectStatus.IN_PROGRESS
        project_id = project.id
    ProjectRepo.for_project(project_id).create_empty("Reviewer check")
    scores: list[ReviewScore] = []
    for case in cases:
        scores.append(score_review(case, _review(project_id, case)))
    with session_scope() as session:
        project = session.get_one(Project, project_id, with_for_update=True)
        cost = spent(session, project_id)
        for task in session.scalars(select(Task).where(Task.project_id == project_id)):
            task.outcome = TaskOutcome.SUCCEEDED
        set_project_status(session, project, ProjectStatus.COMPLETED, actor="platform")
    return {
        "cases": [asdict(s) for s in scores],
        "found": sum(s.found for s in scores),
        "planted": sum(s.planted for s in scores),
        "false_alarms": sum(s.false_alarm for s in scores),
        "without_result": sum(s.decision == "none" for s in scores),
        "cost_usd": round(cost, 4),
    }


def _review(project_id: uuid.UUID, case: ReviewCase) -> dict[str, Any] | None:
    repo = ProjectRepo.for_project(project_id)
    with session_scope() as session:
        project = session.get_one(Project, project_id)
        task = create_task(
            session, project, [], title="Change service.py", description="Implement what the function's docstring says.",
            phase=TaskPhase.IMPLEMENTATION, gate="code", agent_key=AgentKey.BACKEND_DEVELOPER, write_paths=["**"],
        )  # fmt: skip
        # Taken, so that a running worker leaves it alone.
        task.lease_owner = "evaluation"
        task.lease_expires_at = func.now() + func.make_interval(0, 0, 0, 1)
        session.flush()
        key, task_id = task.key, task.id
    root, _ = repo.open_task(key)
    shutil.copytree(case.folder / "before", root, dirs_exist_ok=True)
    base = repo.commit(root, "backend_developer", "Before")
    shutil.copytree(case.folder / "after", root, dirs_exist_ok=True)
    repo.commit(root, "backend_developer", f"{key}: change service.py")
    with session_scope() as session:
        project, task = session.get_one(Project, project_id), session.get_one(Task, task_id)
        task.base_commit = base
    message = "\n\n".join(
        [
            f"# Review {key} Change service.py, attempt 1",
            as_data("The author's report", {"summary": "service.py does what its docstring says."}),
            "Start with git_diff.",
        ]
    )
    try:
        outcome = ask_reviewer(project, task, root, message)
    except Stopped:
        return None
    return outcome.payload if outcome.kind == "submitted" else None
