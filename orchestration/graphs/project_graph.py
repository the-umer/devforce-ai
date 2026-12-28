"""The life of a project.

    intake -> (clarify) -> planning tasks -> plan -> (owner approves) -> tasks -> validation -> sign-off

Tasks run in graphs of their own. This graph only waits until they are finished, so a
decision that one task needs never holds up another.
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from agents.contracts import FinalValidation, ProjectIntake, TaskPlan
from backend.approvals.service import last_comment, latest_for_action, request_approval
from backend.integrations.github import clone_source
from backend.projects.service import close_project, import_folder, reach_milestone, set_project_status
from backend.tasks.service import close_unfinished, project_tasks
from database.models import CodeReviewReport, Project, Task
from database.models.enums import (
    AgentKey,
    ApprovalKind,
    ApprovalStatus,
    ProjectStatus,
    TaskOutcome,
    TaskPhase,
    WorkflowType,
)
from database.session import session_scope
from memory.project_memory.knowledge import build_knowledge_base
from monitoring.events import emit
from orchestration.nodes import gates
from orchestration.nodes.running import RunFailed, as_data, guard, run
from orchestration.routing.plan_rules import plan_problems, renumber
from orchestration.state.graph_state import ProjectState
from orchestration.workflows.stages import (
    create_fix_task,
    create_planned_tasks,
    create_planning_tasks,
    create_quality_tasks,
)
from sandbox.execution.client import SandboxClient
from tools.git.repository import ProjectRepo
from tools.testing.reports import save_report

MANAGER = AgentKey.MANAGER


def _load(session, state: ProjectState, *, lock: bool = False) -> Project:
    project = session.get_one(Project, state["project_id"], with_for_update=lock)
    guard(project)
    return project


# --- Start -------------------------------------------------------------------------


def prepare(state: ProjectState) -> ProjectState:
    with session_scope() as session:
        project = _load(session, state)
    repo = ProjectRepo.for_project(project.id)
    if project.workflow == WorkflowType.NEW_APP:
        repo.create_empty(project.name)
        return {"route": "intake", "round": 1}
    if project.source["type"] == "folder":
        repo.create_from_folder(import_folder(project.source["path"]))
    else:
        clone_source(project, repo)
    # What fails before anything was changed must not be blamed on the change, nor hidden.
    before = gates.Evidence()
    results = gates.run_suites(
        gates.GateInput(repo.integration, "", project.workflow, [], [], [], SandboxClient()),
        before,
        required=False,
    )
    with session_scope() as session:
        project = _load(session, state, lock=True)
        facts = build_knowledge_base(session, project.owner_id, project.id, repo.integration)
        project.source = {
            **project.source, "facts": facts, "baseline": gates.baseline_of(results),
            "baseline_summary": [r.describe()[:600] for r in results],
        }  # fmt: skip
        for result in results:
            save_report(session, project.id, None, 0, result, "baseline", repo.head(repo.integration))
        emit(
            session, "project.imported", actor="platform", project=project,
            summary=f"{facts['total_files']} files, {', '.join(facts['languages']) or 'no known language'}",
        )  # fmt: skip
    return {"route": "intake", "round": 1}


def intake(state: ProjectState) -> ProjectState:
    with session_scope() as session:
        project = _load(session, state)
        source = {k: v for k, v in project.source.items() if k in ("facts", "baseline_summary")}
    parts = [
        f"# New request for project '{project.name}' (workflow `{project.workflow}`)",
        as_data("The owner's request", project.request),
    ]
    if source:
        parts.append(as_data("What the repository scan and the existing tests show", source))
    parts.append(
        "Take the request in: state what the owner wants, judge the complexity, and note risks and assumptions."
    )
    outcome = _manager(project, "intake", 1, "\n\n".join(parts), ProjectIntake)
    if outcome.kind == "waiting":
        return _wait(outcome.approval_id, "intake")
    with session_scope() as session:
        project = _load(session, state, lock=True)
        project.plan = {**project.plan, "intake": outcome.payload}
        project.complexity = outcome.payload["complexity"]
        emit(
            session, "project.understood", actor=MANAGER, project=project, summary=outcome.payload["summary"]
        )
    return {"route": "clarify"}


def clarify(state: ProjectState) -> ProjectState:
    with session_scope() as session:
        project = _load(session, state, lock=True)
        questions = project.plan["intake"]["essential_questions"]
        if questions:
            action = {"questions": questions}
            found = latest_for_action(session, project.id, None, action)
            if not found or found.status == ApprovalStatus.PENDING:
                request = request_approval(
                    session, project, None, kind=ApprovalKind.CLARIFICATION, requested_by=MANAGER,
                    title=f"{len(questions)} question{'s' * (len(questions) > 1)} before planning starts",
                    explanation="\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1)), action=action,
                )  # fmt: skip
                set_project_status(session, project, ProjectStatus.AWAITING_APPROVAL, actor=MANAGER)
                return _wait(str(request.id), "clarify")
            answer = last_comment(session, found.id) or "No answer. Use your judgement."
            project.request += (
                "\n\nQuestions and the owner's answers:\n" + "\n".join(questions) + f"\nAnswer: {answer}"
            )
        set_project_status(session, project, ProjectStatus.PLANNING, actor=MANAGER)
        create_planning_tasks(session, project)
    return {"route": "check", "waiting_for": "planning"}


def _manager(project: Project, purpose: str, number: int, message: str, output, validate=lambda payload: []):
    outcome = run(
        project, None, MANAGER, purpose, message, run_id=f"{project.id}:{purpose}:{number}",
        root=ProjectRepo.for_project(project.id).integration, output=output, validate=validate,
    )  # fmt: skip
    if outcome.kind == "failed":
        raise RunFailed(f"The Manager Agent could not finish '{purpose}': {outcome.reason}.")
    return outcome


# --- Waiting for tasks ---------------------------------------------------------------


def check(state: ProjectState) -> ProjectState:
    """Are the tasks of this stage finished? If one was given up, the owner decides how to go on."""
    with session_scope() as session:
        project = _load(session, state, lock=True)
        tasks = project_tasks(session, project.id)
        failed = [t for t in tasks if t.outcome in (TaskOutcome.FAILED, TaskOutcome.CANCELLED)]
        accepted = set(project.plan.get("without", []))
        new = [t for t in failed if t.key not in accepted]
        if new:
            names = ", ".join(f"{t.key} {t.title}" for t in new)
            if state["waiting_for"] == "planning":
                close_project(
                    session,
                    project,
                    ProjectStatus.FAILED,
                    actor=MANAGER,
                    reason=f"planning could not be finished: {names}",
                )
                return {"route": "end"}
            action = {"continue_without": [f"{t.key}:{t.generation}" for t in new]}
            found = latest_for_action(session, project.id, None, action)
            if not found or found.status == ApprovalStatus.PENDING:
                request = request_approval(
                    session, project, None, kind=ApprovalKind.ESCALATION, requested_by=MANAGER, title=f"Continue without {names}?",
                    explanation="Approve to finish the project without it. Tasks that need it are dropped, and the report says so. "
                    "Reject to stop the project. To try the task again, open it and choose Retry.",
                    action=action,
                )  # fmt: skip
                return _wait(str(request.id), "check")
            if found.status != ApprovalStatus.APPROVED:
                close_project(
                    session, project, ProjectStatus.FAILED, actor="owner", reason=f"stopped without {names}"
                )
                return {"route": "end"}
            project.plan = {**project.plan, "without": sorted(accepted | {t.key for t in new})}
            _drop_dependents(session, project, tasks, new)
        built = [t for t in project_tasks(session, project.id) if t.phase == TaskPhase.IMPLEMENTATION]
        if project.workflow != WorkflowType.DEBUG and built and all(t.outcome for t in built):
            reach_milestone(session, project, 2)
        if any(not t.outcome for t in project_tasks(session, project.id)):
            return {"route": "hold"}
        if state["waiting_for"] == "planning":
            reach_milestone(session, project, 0)
            return {"route": "fix_plan" if project.workflow == WorkflowType.DEBUG else "plan"}
        reach_milestone(session, project, 1 if project.workflow == WorkflowType.DEBUG else 3)
    return {"route": "validate"}


def _drop_dependents(session, project: Project, tasks: list[Task], gone: list[Task]) -> None:
    """Implementation tasks that build on a missing one are dropped. Quality checks still run on what exists."""
    from sqlalchemy import delete, select

    from backend.tasks.service import release_dependents
    from database.models import TaskDependency

    links = session.execute(
        select(TaskDependency.task_id, TaskDependency.depends_on_id).where(
            TaskDependency.project_id == project.id
        )
    ).all()
    missing = {t.id for t in gone}
    by_id = {t.id: t for t in tasks}
    changed = True
    while changed:
        changed = False
        for task_id, needs in links:
            task = by_id[task_id]
            if (
                needs in missing
                and task_id not in missing
                and not task.outcome
                and task.phase != TaskPhase.QUALITY
            ):
                missing.add(task_id)
                close_unfinished(
                    session,
                    project,
                    task,
                    TaskOutcome.CANCELLED,
                    actor=MANAGER,
                    reason="needs a task that was given up",
                )
                changed = True
    project.plan = {
        **project.plan,
        "without": sorted({*project.plan["without"], *(by_id[i].key for i in missing)}),
    }
    session.execute(
        delete(TaskDependency).where(
            TaskDependency.project_id == project.id, TaskDependency.depends_on_id.in_(missing)
        )
    )
    session.flush()
    release_dependents(session, project)


def hold(state: ProjectState) -> ProjectState:
    interrupt({"waiting_for": state["waiting_for"]})
    return {}


# --- Plan ----------------------------------------------------------------------------


def plan(state: ProjectState) -> ProjectState:
    number = state["round"]
    with session_scope() as session:
        project = _load(session, state)
        next_number = len(project_tasks(session, project.id)) + 1
    changing = bool(project.plan.get("delivered_round"))
    required = [] if changing else [
        *(r["key"] for r in project.spec["functional"]), *(s["key"] for s in project.spec["user_stories"]),
    ]  # fmt: skip
    parts = [
        f"# Plan the {'requested changes' if changing else 'implementation'} of '{project.name}'",
        "Read docs/requirements/SRS.md and docs/architecture/ARCHITECTURE.md, and contracts/openapi.yaml if there is one.",
        f"Every one of these must be covered by at least one task: {', '.join(required)}."
        if required
        else "",
        f"Number your tasks from T-{next_number}.",
    ]
    if previous := project.plan.get("proposal"):
        parts.append(as_data("Your previous plan", previous))
    if state.get("feedback"):
        parts.append(as_data("What the owner wants changed", state["feedback"]))
    known = set(required) or None

    def problems(proposal: TaskPlan) -> list[str]:
        return plan_problems(proposal, known or [], project.workflow)

    outcome = _manager(project, "plan", number, "\n\n".join(filter(None, parts)), TaskPlan, problems)
    if outcome.kind == "waiting":
        return _wait(outcome.approval_id, "plan")
    proposal = renumber(TaskPlan.model_validate(outcome.payload), next_number)
    with session_scope() as session:
        project = _load(session, state, lock=True)
        project.plan = {**project.plan, "proposal": proposal.model_dump(mode="json"), "round": number}
        emit(
            session,
            "plan.proposed",
            actor=MANAGER,
            project=project,
            summary=f"{len(proposal.tasks)} tasks: {proposal.summary}",
        )
    return {"route": "approve_plan"}


def approve_plan(state: ProjectState) -> ProjectState:
    with session_scope() as session:
        project = _load(session, state, lock=True)
        proposal = project.plan["proposal"]
        if project.require_plan_approval:
            action = {"plan": proposal, "round": state["round"]}
            found = latest_for_action(session, project.id, None, action)
            if not found or found.status == ApprovalStatus.PENDING:
                request = request_approval(
                    session, project, None, kind=ApprovalKind.PLAN, requested_by=MANAGER,
                    title=f"Approve the plan with {len(proposal['tasks'])} tasks", explanation=proposal["summary"], action=action,
                )  # fmt: skip
                set_project_status(session, project, ProjectStatus.AWAITING_APPROVAL, actor=MANAGER)
                return _wait(str(request.id), "approve_plan")
            if found.status == ApprovalStatus.CHANGES_REQUESTED:
                set_project_status(session, project, ProjectStatus.PLANNING, actor=MANAGER)
                return {
                    "route": "plan",
                    "round": state["round"] + 1,
                    "feedback": last_comment(session, found.id),
                }
            if found.status == ApprovalStatus.REJECTED:
                close_project(
                    session, project, ProjectStatus.CANCELLED, actor="owner", reason="the plan was rejected"
                )
                return {"route": "end"}
        reach_milestone(session, project, 1)
        work = create_planned_tasks(session, project, TaskPlan.model_validate(proposal))
        create_quality_tasks(session, project, work, project.plan.get("delivered_round", 0) + 1)
        set_project_status(session, project, ProjectStatus.IN_PROGRESS, actor=MANAGER)
    return {"route": "check", "waiting_for": "work", "feedback": ""}


def fix_plan(state: ProjectState) -> ProjectState:
    with session_scope() as session:
        project = _load(session, state, lock=True)
        tasks = project_tasks(session, project.id)
        create_fix_task(session, project, next(t for t in tasks if t.gate == "reproduction"))
        set_project_status(session, project, ProjectStatus.IN_PROGRESS, actor=MANAGER)
    return {"route": "check", "waiting_for": "work"}


# --- Validation and delivery ------------------------------------------------------------


def validate(state: ProjectState) -> ProjectState:
    number = state["round"]
    with session_scope() as session:
        project = _load(session, state)
        tasks = project_tasks(session, project.id)
    repo = ProjectRepo.for_project(project.id)
    commit = repo.head(repo.integration)
    criteria = [c for s in project.spec.get("user_stories", []) for c in s["acceptance_criteria"]]
    criteria = criteria or [c for t in tasks for c in t.acceptance_criteria]
    from agents.contracts import AcceptanceCriterion

    parsed = [AcceptanceCriterion.model_validate(c) for c in criteria]
    gate = gates.GateInput(
        repo.integration,
        "main",
        project.workflow,
        [],
        [],
        parsed,
        SandboxClient(),
        project.source.get("baseline", {}),
    )
    # The facts for this exact commit are collected once and reused if the run continues after a pause.
    facts = (
        project.final_report
        if project.final_report.get("commit") == commit and "checks" in project.final_report
        else None
    )
    if not facts:
        found = gates.Evidence()
        results = gates.run_suites(gate, found, required=project.workflow == WorkflowType.NEW_APP)
        gates.check_criteria(gate, found, results)
        facts = {
            "commit": commit, "checks": found.checks, "passed": found.passed,
            "suites": [{"suite": r.suite, "state": str(r.state), "passed": r.passed, "failed": r.failed, "skipped": r.skipped,
                        "coverage_percent": r.coverage_percent} for r in results],
            "tasks": [{"key": t.key, "title": t.title, "status": t.status, "outcome": t.outcome, "attempts": t.attempt,
                       "report": t.latest_report} for t in tasks],
            "changed_files": repo.changed_files(repo.integration, "main")[:400],
        }  # fmt: skip
        with session_scope() as session:
            project = _load(session, state, lock=True)
            for result in results:
                save_report(session, project.id, None, number, result, "validation", commit)
            reviews = session.query(CodeReviewReport).filter_by(project_id=project.id).all()
            facts["reviews"] = {
                "total": len(reviews),
                "rejected": sum(r.decision == "rejected" for r in reviews),
            }
            project.final_report = facts
            build_knowledge_base(session, project.owner_id, project.id, repo.integration)

    status = {c["name"].split(":")[0]: c["passed"] for c in facts["checks"]}

    def problems(report: FinalValidation) -> list[str]:
        given = {v.criterion_id for v in report.criteria}
        wrong = [v.criterion_id for v in report.criteria if v.met and status.get(v.criterion_id) is False]
        missing = [c.id for c in parsed if c.id not in given]
        return [
            *([f"Give a verdict for: {', '.join(missing)}"] if missing else []),
            *([f"The checks show that these are not met: {', '.join(wrong)}"] if wrong else []),
            *(["The checks did not all pass, so ready_for_owner must be false."] if report.ready_for_owner and not facts["passed"] else []),
        ]  # fmt: skip

    message = "\n\n".join([
        f"# Validate the result of '{project.name}'",
        as_data("The owner's request", project.request),
        as_data("Acceptance criteria", criteria),
        as_data("What the platform measured on the final version", facts),
        "Judge every criterion and write the summary for the owner.",
    ])  # fmt: skip
    outcome = _manager(project, "validate", number, message, FinalValidation, problems)
    if outcome.kind == "waiting":
        return _wait(outcome.approval_id, "validate")
    with session_scope() as session:
        project = _load(session, state, lock=True)
        project.final_report = {**facts, "validation": outcome.payload, "round": number}
        if project.workflow == WorkflowType.DEBUG:
            fix = next(t for t in tasks if t.gate == "code")
            project.final_report = {**project.final_report, "resolution": fix.result.get("work", {})}
    return {"route": "signoff"}


def signoff(state: ProjectState) -> ProjectState:
    with session_scope() as session:
        project = _load(session, state, lock=True)
        report = project.final_report
        action = {
            "deliver": report["commit"],
            "round": state["round"],
            "ready": report["validation"]["ready_for_owner"],
        }
        found = latest_for_action(session, project.id, None, action)
        if not found or found.status == ApprovalStatus.PENDING:
            failing = [c["name"] for c in report["checks"] if not c["passed"] and not c["informational"]]
            words = report["validation"]["summary"]
            if failing:
                words += "\n\nThese checks did not pass:\n" + "\n".join(f"- {f}" for f in failing[:20])
            request = request_approval(
                session, project, None, kind=ApprovalKind.SIGNOFF, requested_by=MANAGER,
                title="Accept the finished project" if not failing else "The project is finished, but some checks failed",
                explanation=words + "\n\nApprove to merge it into the project's main branch. Nothing is published or deployed.",
                action=action,
            )  # fmt: skip
            set_project_status(session, project, ProjectStatus.AWAITING_SIGNOFF, actor=MANAGER)
            return _wait(str(request.id), "signoff")
        if found.status == ApprovalStatus.CHANGES_REQUESTED:
            if project.workflow == WorkflowType.DEBUG:
                return _reopen_fix(session, project, last_comment(session, found.id), state)
            project.plan = {**project.plan, "delivered_round": project.plan.get("delivered_round", 0) + 1}
            set_project_status(session, project, ProjectStatus.PLANNING, actor="owner")
            return {"route": "plan", "round": state["round"] + 1, "feedback": last_comment(session, found.id)}
        if found.status != ApprovalStatus.APPROVED:
            close_project(
                session, project, ProjectStatus.CANCELLED, actor="owner", reason="the result was not accepted"
            )
            return {"route": "end"}
        commit = ProjectRepo.for_project(project.id).merge_to_main(f"Deliver {project.name}")
        project.final_report = {**report, "main_commit": commit}
        reach_milestone(session, project, 2 if project.workflow == WorkflowType.DEBUG else 4)
        set_project_status(session, project, ProjectStatus.COMPLETED, actor="owner")
    return {"route": "end"}


def _reopen_fix(session, project: Project, comment: str, state: ProjectState) -> ProjectState:
    from backend.tasks.service import create_task

    create_task(
        session, project, [], title="Improve the fix", agent_key=AgentKey.DEBUGGER, gate="code", phase=TaskPhase.IMPLEMENTATION,
        description=f"The owner looked at the fix and asks for changes:\n{comment}", write_paths=["**"],
        acceptance_criteria=[c for t in project_tasks(session, project.id) for c in t.acceptance_criteria][:20],
    )  # fmt: skip
    set_project_status(session, project, ProjectStatus.IN_PROGRESS, actor="owner")
    return {"route": "check", "waiting_for": "work", "round": state["round"] + 1}


# --- Graph -------------------------------------------------------------------------------


def _wait(approval_id: str, then: str) -> ProjectState:
    return {"route": "wait", "approval_id": approval_id, "after_wait": then}


def wait(state: ProjectState) -> ProjectState:
    interrupt({"approval_id": state["approval_id"]})
    return {}


NODES: dict[str, Any] = {
    "prepare": prepare, "intake": intake, "clarify": clarify, "check": check, "plan": plan, "approve_plan": approve_plan,
    "fix_plan": fix_plan, "validate": validate, "signoff": signoff,
}  # fmt: skip


def build(checkpointer):
    graph = StateGraph(ProjectState)
    for name, node in NODES.items():
        graph.add_node(name, node)
        graph.add_conditional_edges(name, _route, [*NODES, "hold", "wait", END])
    graph.add_node("hold", hold)
    graph.add_node("wait", wait)
    graph.add_edge(START, "prepare")
    graph.add_edge("hold", "check")
    graph.add_conditional_edges("wait", lambda state: state["after_wait"], [*NODES])
    return graph.compile(checkpointer=checkpointer)


def _route(state: ProjectState) -> str:
    return END if state["route"] == "end" else state["route"]


__all__ = ["build"]
