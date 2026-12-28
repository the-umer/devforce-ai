"""The life of one task.

    prepare -> work -> evidence -> review -> testing (or audit) -> confirm -> integrate

A failed check goes to `retry`, which picks the agent that has to fix it. When the
attempts are used up, the owner decides. Which stages a task passes depends on its gate.

Agents do the work. Whether it is good enough is decided by orchestration/nodes/gates.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import text

from agents.contracts import (
    AcceptanceCriterion,
    ArchitectureDesign,
    ReproductionReport,
    RequirementSpec,
    ReviewReport,
    SecurityReport,
    TestingReport,
)
from agents.registry import AGENTS
from agents.runtime import RunOutcome
from backend.approvals.service import last_comment, latest_for_action, request_approval
from backend.tasks.service import (
    assign,
    close_unfinished,
    complete_task,
    describe,
    project_tasks,
    send_message,
    set_status,
)
from database.models import CodeReviewReport, Project, ProjectRequirement, Task
from database.models.enums import (
    AgentKey,
    ApprovalKind,
    ApprovalStatus,
    MessageType,
    TaskOutcome,
    TaskStatus,
    WorkflowType,
)
from database.session import get_engine, session_scope
from memory.agent_memory.lessons import save_lesson
from memory.retrieval.store import remember
from monitoring.events import emit
from orchestration.nodes import documents, gates
from orchestration.nodes.running import Stopped, as_data, guard, project_and_task, run
from orchestration.state.graph_state import TaskState
from sandbox.execution.client import SandboxClient
from tools.git.repository import MergeConflict, ProjectRepo
from tools.testing.reports import save_report
from tools.testing.tools import security_scan

# Gates whose result is reviewed by the Code Reviewer.
_REVIEWED = {"code", "tests", "security", "deployment"}
_QA_PATHS = list(AGENTS[AgentKey.QA_ENGINEER].write_paths)


# --- prepare ---------------------------------------------------------------------


def prepare(state: TaskState) -> TaskState:
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"])
        guard(project, task)
        repo = ProjectRepo.for_project(project.id)
        existed = repo.task_dir(task.key).exists()
        _, base = repo.open_task(task.key)
        problem = _refresh(repo, task) if existed else ""
        task.branch = f"devforce/{task.key}"
        task.base_commit = repo.open_task(task.key)[1] if existed else base
        assign(session, project, task, task.agent_key, by=AgentKey.MANAGER)
        set_status(session, project, task, TaskStatus.ASSIGNED, actor=AgentKey.MANAGER)
        send_message(
            session, project, sender=task.agent_key, receiver=AgentKey.MANAGER, task=task,
            message_type=MessageType.TASK_ACCEPTED, content={"attempt": task.attempt},
        )  # fmt: skip
        first = {"tests": "testing", "security": "audit"}.get(task.gate, "work")
        return {"worker": task.agent_key, "feedback": problem, "route": "work" if problem else first}


def _refresh(repo: ProjectRepo, task: Task) -> str:
    """Bring in what other tasks have merged since. A conflict becomes work for the agent."""
    repo.commit(repo.task_dir(task.key), task.agent_key, f"{task.key}: work in progress")
    try:
        repo.update_from_integration(task.key)
        return ""
    except MergeConflict as conflict:
        return (
            f"Your changes collide with work that was merged meanwhile, in: {', '.join(conflict.files)}. "
            "Undo your changes to the lines that collide, or make your version compatible."
        )


# --- work ------------------------------------------------------------------------


def work(state: TaskState) -> TaskState:
    worker = state["worker"]
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"])
        guard(project, task)
        task.active_agent = worker
        set_status(session, project, task, TaskStatus.IN_PROGRESS, actor=worker)
        message = _work_message(session, project, task, worker, state.get("feedback", ""))
    repo = ProjectRepo.for_project(project.id)
    root = repo.task_dir(task.key)
    output = ReproductionReport if task.gate == "reproduction" else None
    outcome = run(
        project, task, worker, "work", message, run_id=_run_id(task, "work"), root=root, base_commit=task.base_commit or "",
        write_paths=_scope(task, worker), output=output, validate=_work_rules(task, root),
    )  # fmt: skip
    if outcome.kind == "waiting":
        return _wait(outcome.approval_id, "work")
    if outcome.kind == "failed":
        return {"route": "retry", "feedback": f"The previous run ended without a result: {outcome.reason}."}

    payload = outcome.payload
    if task.gate == "documents":
        _write_documents(root, task, payload)
    repo.commit(root, worker, f"{task.key}: {task.title}")
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"], lock=True)
        task.result = {**task.result, "work": payload, "worker": worker}
        task.latest_report = payload.get("summary") or payload.get("fix")
        send_message(
            session, project, sender=worker, receiver=AgentKey.MANAGER, task=task,
            message_type=MessageType.PROGRESS_UPDATE, content={"submitted": payload},
        )  # fmt: skip
    return {"route": "evidence"}


def _run_id(task: Task, purpose: str) -> str:
    return f"{task.id}:{task.generation}:{task.attempt}:{purpose}"


def _scope(task: Task, worker: str) -> list[str]:
    if worker == task.agent_key and task.gate != "tests":
        return task.write_paths
    if worker == AgentKey.DEBUGGER and task.gate in ("tests", "security"):
        # A cross-cutting defect can be anywhere in the product.
        return ["**"]
    return [*task.write_paths, *_QA_PATHS]


def _work_message(session, project: Project, task: Task, worker: str, feedback: str) -> str:
    parts = [
        f"# Your task: {task.key} {task.title}",
        "```json\n" + describe(session, project, task, worker).model_dump_json(indent=1) + "\n```",
        f"The project is '{project.name}', workflow `{project.workflow}`. Your working copy is ready.",
    ]
    if task.phase == "planning":
        parts.append(as_data("The owner's request", project.request))
        if intake := project.plan.get("intake"):
            parts.append(as_data("The Manager Agent's reading of the request", intake))
        if facts := project.source.get("facts"):
            parts.append(as_data("What the repository scan found", facts))
    else:
        have = [d for d in ("docs/requirements/SRS.md", "docs/architecture/ARCHITECTURE.md", "contracts/openapi.yaml")
                if (ProjectRepo.for_project(project.id).task_dir(task.key) / d).is_file()]  # fmt: skip
        if have:
            parts.append(f"Read what applies to your task in: {', '.join(have)}.")
    if project.workflow == WorkflowType.DEBUG:
        parts.append(as_data("The bug report", project.request))
        found = next(
            (t for t in project_tasks(session, project.id) if t.gate == "reproduction" and t.id != task.id),
            None,
        )
        if found and found.result.get("work"):
            parts.append(as_data("How it was reproduced", found.result["work"]))
    if feedback:
        parts.append(
            f"# Attempt {task.attempt} of {task.max_attempts}\nYour working copy still holds the earlier work. "
            f"Correct these problems:\n\n{as_data('Problems found', feedback)}"
        )
        if worker == AgentKey.DEBUGGER and task.agent_key != worker:
            parts.append("You take over from another agent. Find the cause and fix it.")
    return "\n\n".join(parts)


def _work_rules(task: Task, root: Path):
    """Checks that the agent can still correct before it hands in."""
    if task.agent_key == AgentKey.REQUIREMENT_ANALYST:
        return _spec_problems
    if task.agent_key == AgentKey.ARCHITECT:

        def design_problems(design: ArchitectureDesign) -> list[str]:
            if design.api_contract_path is None:
                return []
            from tools.testing.tools import openapi_problem

            problem = openapi_problem(root, design.api_contract_path)
            return [problem] if problem else []

        return design_problems
    if task.gate in ("code", "tests", "security", "documentation", "deployment"):
        return lambda report: (
            []
            if ProjectRepo.changed_files(root, task.base_commit or "HEAD")
            else ["You have not changed any file."]
        )
    return lambda report: []


def _spec_problems(spec: RequirementSpec) -> list[str]:
    problems = []
    ids = [c.id for s in spec.user_stories for c in s.acceptance_criteria]
    if repeated := sorted({i for i in ids if ids.count(i) > 1}):
        problems.append(f"Acceptance criteria IDs are used twice: {', '.join(repeated)}")
    keys = [r.key for r in [*spec.functional, *spec.non_functional]]
    if len(keys) != len(set(keys)) or len({s.key for s in spec.user_stories}) != len(spec.user_stories):
        problems.append("Requirement and story keys must be unique.")
    covered = {k for s in spec.user_stories for k in s.requirement_keys}
    if missing := sorted({r.key for r in spec.functional} - covered):
        problems.append(f"No user story covers: {', '.join(missing)}")
    if unknown := sorted(covered - set(keys)):
        problems.append(f"Stories refer to requirements that do not exist: {', '.join(unknown)}")
    return problems


def _write_documents(root: Path, task: Task, payload: dict[str, Any]) -> None:
    if task.agent_key == AgentKey.REQUIREMENT_ANALYST:
        files = {"docs/requirements/SRS.md": documents.srs(RequirementSpec.model_validate(payload))}
    else:
        files = documents.architecture(ArchitectureDesign.model_validate(payload))
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content)


# --- evidence ----------------------------------------------------------------------


def _gate_input(project: Project, task: Task, root: Path) -> gates.GateInput:
    return gates.GateInput(
        root=root, base_commit=task.base_commit or "", workflow=project.workflow, write_paths=task.write_paths,
        expected_outputs=task.expected_outputs, criteria=[AcceptanceCriterion.model_validate(c) for c in task.acceptance_criteria],
        sandbox=SandboxClient(), baseline=project.source.get("baseline", {}),
    )  # fmt: skip


def evidence(state: TaskState) -> TaskState:
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"])
        guard(project, task)
        task.active_agent = None
    root = ProjectRepo.for_project(project.id).task_dir(task.key)
    gate = _gate_input(project, task, root)
    found = gates.Evidence()
    changed = gates.check_changes(gate, found)
    if found.passed:
        payload = task.result.get("work", {})
        if task.gate == "reproduction":
            gates.check_reproduction(gate, found, payload)
        elif task.gate == "deployment":
            gates.check_deployment(gate, found, payload)
        elif task.gate == "documentation":
            gates.check_documentation(gate, found, payload)
        elif task.gate in ("code", "tests", "security"):
            gates.check_code(gate, found, changed, tests_required=project.workflow == WorkflowType.NEW_APP)
        if task.gate != "tests":
            gates.check_outputs(gate, found)
        gates.check_criteria(gate, found, None)
    _record_evidence(state, "evidence", found, root)
    if not found.passed:
        return {"route": "retry", "feedback": found.failures()}
    return {"route": "review" if task.gate in _REVIEWED else "confirm"}


def _record_evidence(state: TaskState, stage: str, found: gates.Evidence, root: Path) -> None:
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"], lock=True)
        commit = ProjectRepo.head(root)
        for suite in found.suites:
            save_report(session, project.id, task.id, task.attempt, suite, f"{stage}_gate", commit)
        # The checks of this attempt only: an earlier pass says nothing about changed code.
        kept = task.result.get("checks", {}) if task.result.get("checks_attempt") == task.attempt else {}
        task.result = {
            **task.result,
            "checks": {**kept, stage: found.as_dict()},
            "checks_attempt": task.attempt,
        }
        bad = [c["name"] for c in found.checks if not c["passed"] and not c["informational"]]
        emit(
            session, "gate.passed" if found.passed else "gate.failed", actor="platform", project=project, task_id=task.id,
            summary=f"{task.key} {stage}: " + (f"{len(found.checks)} checks passed" if found.passed else "; ".join(bad)[:500]),
            data={"stage": stage, "checks": len(found.checks), "failed": bad[:20]},
        )  # fmt: skip


# --- review ------------------------------------------------------------------------


def ask_reviewer(project: Project, task: Task, root: Path, message: str) -> RunOutcome:
    """The evaluation uses this too, so that it measures the reviewer that projects get."""
    judged = {c["id"] for c in task.acceptance_criteria if c["check"] == "judgement"}

    def problems(report: ReviewReport) -> list[str]:
        missing = judged - {v.criterion_id for v in report.judged_criteria}
        serious = [f for f in report.findings if f.severity != "minor"]
        return [
            *([f"Give a verdict for: {', '.join(sorted(missing))}"] if missing else []),
            *(f"There is no file '{f.file}'." for f in report.findings if not (root / f.file).exists()),
            *(["A critical or major finding means the decision is 'rejected'."] if serious and report.decision == "approved" else []),
            *(["Explain a rejection with at least one finding."] if report.decision == "rejected" and not report.findings
              and all(v.met for v in report.judged_criteria) else []),
        ]  # fmt: skip

    return run(
        project, task, AgentKey.CODE_REVIEWER, "review", message, run_id=_run_id(task, "review"), root=root,
        base_commit=task.base_commit or "", validate=problems,
    )  # fmt: skip


def review(state: TaskState) -> TaskState:
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"])
        guard(project, task)
        task.active_agent = AgentKey.CODE_REVIEWER
        set_status(session, project, task, TaskStatus.UNDER_REVIEW, actor=AgentKey.MANAGER)
        _send_once(session, project, task, state, MessageType.REVIEW_REQUEST, AgentKey.CODE_REVIEWER)
        message = "\n\n".join([
            f"# Review {task.key} {task.title}, attempt {task.attempt}",
            "```json\n" + describe(session, project, task).model_dump_json(indent=1) + "\n```",
            as_data("The author's report", task.result.get("work", {})),
            as_data("Automatic checks", [c["name"] for c in task.result["checks"]["evidence"]["checks"]]),
            "Start with git_diff.",
        ])  # fmt: skip
    root = ProjectRepo.for_project(project.id).task_dir(task.key)
    outcome = ask_reviewer(project, task, root, message)
    if outcome.kind == "waiting":
        return _wait(outcome.approval_id, "review")
    if outcome.kind == "failed":
        return {"route": "retry", "feedback": f"The review ended without a result: {outcome.reason}."}
    report = outcome.payload
    unmet = [v for v in report["judged_criteria"] if not v["met"]]
    accepted = report["decision"] == "approved" and not unmet
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"], lock=True)
        session.add(
            CodeReviewReport(
                project_id=project.id, task_id=task.id, attempt=task.attempt, reviewer=AgentKey.CODE_REVIEWER, kind="code",
                decision="approved" if accepted else "rejected", summary=report["summary"], findings=report["findings"],
            )
        )  # fmt: skip
        task.active_agent = None
        checks = {
            "passed": accepted,
            "checks": [
                {
                    "name": "Code review",
                    "passed": accepted,
                    "detail": report["summary"],
                    "informational": False,
                }
            ],
        }
        task.result = {**task.result, "checks": {**task.result["checks"], "review": checks}}
        send_message(
            session, project, sender=AgentKey.CODE_REVIEWER, receiver=AgentKey.MANAGER, task=task,
            message_type=MessageType.REVIEW_FEEDBACK, content=report,
        )  # fmt: skip
        emit(
            session, "review.finished", actor=AgentKey.CODE_REVIEWER, project=project, task_id=task.id,
            summary=f"{task.key} {'approved' if accepted else 'rejected'} with {len(report['findings'])} findings",
            data={"decision": "approved" if accepted else "rejected", "findings": len(report["findings"])},
        )  # fmt: skip
    if not accepted:
        words = gates.findings_text(report["findings"]) + "".join(
            f"\n\n{v['criterion_id']} is not met: {v['evidence']}" for v in unmet
        )
        return {"route": "retry", "feedback": f"The Code Reviewer rejected the change.\n\n{words}"}
    return {"route": {"security": "audit", "deployment": "confirm"}.get(task.gate, "testing")}


def _send_once(
    session, project: Project, task: Task, state: TaskState, kind: MessageType, receiver: str
) -> None:
    """A node can run again after a pause. The message should still appear only once per attempt."""
    marker = f"{kind}:{receiver}:{task.generation}:{task.attempt}"
    if marker in task.result.get("sent", []):
        return
    task.result = {**task.result, "sent": [*task.result.get("sent", []), marker]}
    send_message(
        session, project, sender=AgentKey.MANAGER, receiver=receiver, task=task, message_type=kind,
        content={"task": task.key, "title": task.title, "attempt": task.attempt},
    )  # fmt: skip


# --- testing -----------------------------------------------------------------------


def testing(state: TaskState) -> TaskState:
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"])
        guard(project, task)
        task.active_agent = AgentKey.QA_ENGINEER
        set_status(session, project, task, TaskStatus.TESTING, actor=AgentKey.MANAGER)
        if task.agent_key != AgentKey.QA_ENGINEER:
            _send_once(session, project, task, state, MessageType.TASK_ASSIGNMENT, AgentKey.QA_ENGINEER)
        whole = task.gate == "tests"
        message = "\n\n".join([
            f"# Test {'the whole product' if whole else task.key + ' ' + task.title}, attempt {task.attempt}",
            "```json\n" + describe(session, project, task, AgentKey.QA_ENGINEER).model_dump_json(indent=1) + "\n```",
            "Check that the parts work together, and that every `test` criterion above is covered by a passing test."
            if whole else "Write the tests that are missing for this task's criteria, and run the suite.",
            *([as_data("What was just fixed", task.result["work"])] if task.attempt > 1 and task.result.get("work") else []),
            *([as_data("Problems in the previous round", state["feedback"])] if state.get("feedback") else []),
        ])  # fmt: skip
    repo = ProjectRepo.for_project(project.id)
    root = repo.task_dir(task.key)
    outcome = run(
        project, task, AgentKey.QA_ENGINEER, "testing", message, run_id=_run_id(task, "testing"), root=root,
        base_commit=task.base_commit or "", write_paths=_QA_PATHS, output=TestingReport,
    )  # fmt: skip
    if outcome.kind == "waiting":
        return _wait(outcome.approval_id, "testing")
    if outcome.kind == "failed":
        return {"route": "retry_testing", "feedback": f"Testing ended without a result: {outcome.reason}."}
    repo.commit(root, AgentKey.QA_ENGINEER, f"{task.key}: tests")

    gate = _gate_input(project, task, root)
    found = gates.Evidence()
    results = gates.run_suites(gate, found, required=True)
    product_fails = not found.passed
    gates.check_criteria(gate, found, results)
    _record_evidence(state, "testing", found, root)
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"], lock=True)
        task.active_agent = None
        task.result = {**task.result, "testing": outcome.payload}
        send_message(
            session, project, sender=AgentKey.QA_ENGINEER, receiver=AgentKey.MANAGER, task=task,
            message_type=MessageType.PROGRESS_UPDATE,
            content={"report": outcome.payload, "results": [r.describe()[:1500] for r in results], "passed": found.passed},
        )  # fmt: skip
    if found.passed:
        return {"route": "confirm"}
    if product_fails:
        return {"route": "retry", "worker": AgentKey.DEBUGGER, "feedback": found.failures()}
    # The product works, but a criterion has no passing test yet: that is QA's to finish.
    return {"route": "retry_testing", "feedback": found.failures()}


# --- audit -------------------------------------------------------------------------


def audit(state: TaskState) -> TaskState:
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"])
        guard(project, task)
        task.active_agent = AgentKey.SECURITY_ENGINEER
        set_status(session, project, task, TaskStatus.TESTING, actor=AgentKey.MANAGER)
        existing = project.workflow != WorkflowType.NEW_APP
        message = "\n\n".join([
            f"# Security review, round {task.attempt}",
            "```json\n" + describe(session, project, task).model_dump_json(indent=1) + "\n```",
            *(["This repository existed before. Report problems in what this project changed: "
               + ", ".join(ProjectRepo.changed_files(ProjectRepo.for_project(project.id).integration, "main")[:80])] if existing else []),
            *([as_data("What was just fixed", task.result["work"])] if task.attempt > 1 and task.result.get("work") else []),
        ])  # fmt: skip
    repo = ProjectRepo.for_project(project.id)
    root = repo.task_dir(task.key)

    def problems(report: SecurityReport) -> list[str]:
        return [f"There is no file '{f.file}'." for f in report.findings if not (root / f.file).exists()]

    outcome = run(
        project, task, AgentKey.SECURITY_ENGINEER, "audit", message, run_id=_run_id(task, "audit"), root=root,
        base_commit=task.base_commit or "", output=SecurityReport, validate=problems,
    )  # fmt: skip
    if outcome.kind == "waiting":
        return _wait(outcome.approval_id, "audit")
    if outcome.kind == "failed":
        return {
            "route": "retry",
            "worker": "",
            "feedback": f"The security review ended without a result: {outcome.reason}.",
        }
    scans = security_scan(SandboxClient(), root)
    if existing:
        ours = set(ProjectRepo.changed_files(root, "main"))
        scans["secrets"]["findings"] = [f for f in scans["secrets"]["findings"] if f["file"] in ours]
    found = gates.Evidence()
    gates.check_security(found, outcome.payload, scans, root)
    if found.passed:
        (root / "docs/security").mkdir(parents=True, exist_ok=True)
        (root / "docs/security/SECURITY_REVIEW.md").write_text(documents.security(outcome.payload, scans))
        repo.commit(root, AgentKey.SECURITY_ENGINEER, f"{task.key}: security review")
    _record_evidence(state, "audit", found, root)
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"], lock=True)
        task.active_agent = None
        task.result = {**task.result, "security": outcome.payload}
        session.add(
            CodeReviewReport(
                project_id=project.id, task_id=task.id, attempt=task.attempt, reviewer=AgentKey.SECURITY_ENGINEER, kind="security",
                decision="approved" if found.passed else "rejected", summary=outcome.payload["summary"],
                findings=outcome.payload["findings"],
            )
        )  # fmt: skip
        send_message(
            session, project, sender=AgentKey.SECURITY_ENGINEER, receiver=AgentKey.MANAGER, task=task,
            message_type=MessageType.REVIEW_FEEDBACK, content=outcome.payload,
        )  # fmt: skip
    if found.passed:
        return {"route": "confirm"}
    scanner_down = any(c["name"].startswith("Scanner ") and not c["passed"] for c in found.checks)
    return {
        "route": "retry",
        "worker": "" if scanner_down else AgentKey.DEBUGGER,
        "feedback": found.failures(),
    }


# --- confirm and integrate -----------------------------------------------------------


def confirm(state: TaskState) -> TaskState:
    """Some tasks are marked as needing the owner's agreement before their result is merged."""
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"])
        guard(project, task)
        if not task.requires_approval:
            return {"route": "integrate"}
        root = ProjectRepo.for_project(project.id).task_dir(task.key)
        action = {"merge_task": task.key, "commit": ProjectRepo.head(root)}
        found = latest_for_action(session, project.id, task.id, action)
        if found and found.status == ApprovalStatus.APPROVED:
            return {"route": "integrate"}
        if found and found.status in (ApprovalStatus.CHANGES_REQUESTED, ApprovalStatus.REJECTED):
            return {
                "route": "retry",
                "feedback": f"The owner did not accept the result: {last_comment(session, found.id)}",
            }
        files = ProjectRepo.changed_files(root, task.base_commit or "")
        request = request_approval(
            session, project, task, kind=ApprovalKind.ACTION, requested_by=AgentKey.MANAGER,
            title=f"Accept the result of {task.key} {task.title}",
            explanation="All checks passed. Changed files: " + ", ".join(files[:40]), action=action,
        )  # fmt: skip
        return _wait(str(request.id), "confirm")


def integrate(state: TaskState) -> TaskState:
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"])
        guard(project, task)
    repo = ProjectRepo.for_project(project.id)
    root = repo.task_dir(task.key)
    # One merge at a time per project. The lock belongs to this connection and ends with it.
    with get_engine().connect() as connection:
        connection.execute(
            text("SELECT pg_advisory_lock(hashtextextended(:key, 0))"), {"key": f"merge:{project.id}"}
        )
        try:
            before = repo.head(root)
            if problem := _refresh(repo, task):
                return {"route": "retry", "feedback": problem}
            if repo.head(root) != before and task.gate in _REVIEWED:
                # Other work came in, so the earlier test results no longer describe this code.
                found = gates.Evidence()
                gates.run_suites(_gate_input(project, task, root), found, required=False)
                _record_evidence(state, "merge", found, root)
                if found.checks and not found.passed:
                    return {"route": "retry", "worker": AgentKey.DEBUGGER, "feedback": found.failures()}
            commit = repo.merge_task(task.key, task.title)
        finally:
            connection.execute(
                text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), {"key": f"merge:{project.id}"}
            )
            connection.commit()
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"], lock=True)
        guard(project, task)
        stages = task.result.get("checks", {})
        proof = {
            "passed": bool(stages) and all(s["passed"] for s in stages.values()), "commit": commit,
            "stages": {name: s["checks"] for name, s in stages.items()},
        }  # fmt: skip
        complete_task(session, project, task, proof, commit)
        send_message(
            session, project, sender=task.agent_key, receiver=AgentKey.MANAGER, task=task,
            message_type=MessageType.TASK_COMPLETED, content={"commit": commit, "summary": task.latest_report or ""},
        )  # fmt: skip
        _remember_result(session, project, task)
    repo.close_task(task.key)
    return {"route": "end"}


def _remember_result(session, project: Project, task: Task) -> None:
    payload = task.result.get("work") or task.result.get("testing") or {}

    def save(kind: str, key: str, content: str) -> None:
        remember(session, project.owner_id, project.id, kind, key, content, task.key)

    if task.agent_key == AgentKey.REQUIREMENT_ANALYST:
        spec = RequirementSpec.model_validate(payload)
        project.spec = payload
        project.complexity = spec.complexity
        rows: list[tuple[str, str, str, list[Any]]] = [
            (r.key, "functional", r.text, []) for r in spec.functional
        ]
        rows += [(r.key, "non_functional", r.text, []) for r in spec.non_functional]
        rows += [
            (
                s.key,
                "story",
                f"As {s.as_a}, I want {s.i_want}, so that {s.so_that}.",
                [c.model_dump() for c in s.acceptance_criteria],
            )
            for s in spec.user_stories
        ]
        session.query(ProjectRequirement).filter_by(project_id=project.id).delete()
        for key, kind, words, criteria in rows:
            session.add(
                ProjectRequirement(
                    project_id=project.id, key=key, kind=kind, text=words, acceptance_criteria=criteria
                )
            )
            save("requirement", key, words)
    elif task.agent_key == AgentKey.ARCHITECT:
        design = ArchitectureDesign.model_validate(payload)
        project.plan = {**project.plan, "architecture": payload}
        for record in design.decisions:
            save("decision", record.title, f"{record.context}\n{record.decision}\n{record.consequences}")
        for name, use in design.components.items():
            save("architecture", name, use)
    elif summary := (payload.get("summary") or payload.get("fix")):
        save("task", task.key, f"{task.title}\n{summary}")
    if task.result.get("worker") == AgentKey.DEBUGGER and payload.get("root_cause"):
        save("bug", task.key, f"Cause: {payload['root_cause']}\nFix: {payload['fix']}")
    if lesson := payload.get("lesson"):
        save_lesson(session, project.owner_id, task.result.get("worker", task.agent_key), task, lesson)


# --- retry, escalation and waiting ------------------------------------------------------


def retry(state: TaskState) -> TaskState:
    return _next_attempt(state, "work")


def retry_testing(state: TaskState) -> TaskState:
    return _next_attempt(state, "testing")


def _next_attempt(state: TaskState, stage: str) -> TaskState:
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"], lock=True)
        guard(project, task)
        worker = state.get("worker") or task.agent_key
        if worker in (AgentKey.QA_ENGINEER, AgentKey.SECURITY_ENGINEER) and task.gate in (
            "tests",
            "security",
        ):
            stage = {"tests": "testing", "security": "audit"}[task.gate]
        send_message(
            session, project, sender=worker, receiver=AgentKey.MANAGER, task=task, message_type=MessageType.TASK_FAILED,
            content={"attempt": task.attempt, "problems": state.get("feedback", "")[:6000]},
        )  # fmt: skip
        if task.attempt >= task.max_attempts:
            return {"route": "escalate", "after_wait": stage}
        task.attempt += 1
        _keep_checks(task, stage)
        _announce_retry(session, project, task, worker, state.get("feedback", ""))
    repo = ProjectRepo.for_project(project.id)
    problem = _refresh(repo, task)
    with session_scope() as session:
        session.get_one(Task, task.id).base_commit = repo.open_task(task.key)[1]
    if problem:
        return {"route": "work", "worker": worker, "feedback": f"{state.get('feedback', '')}\n\n{problem}"}
    return {"route": stage, "worker": worker}


def _keep_checks(task: Task, stage: str) -> None:
    """If only the tests are repeated, the product code is unchanged and its checks still hold."""
    if stage == "testing":
        kept = {k: v for k, v in task.result.get("checks", {}).items() if k in ("evidence", "review")}
        task.result = {**task.result, "checks": kept, "checks_attempt": task.attempt}


def _announce_retry(session, project: Project, task: Task, worker: str, feedback: str) -> None:
    assign(session, project, task, worker, by=AgentKey.MANAGER)
    emit(
        session, "task.retry", actor=AgentKey.MANAGER, project=project, task_id=task.id,
        summary=f"{task.key} attempt {task.attempt} goes to {worker}: {feedback.strip().splitlines()[0][:200] if feedback.strip() else ''}",
        data={"attempt": task.attempt, "agent": worker},
    )  # fmt: skip


def escalate(state: TaskState) -> TaskState:
    """All attempts are used. The owner chooses: more attempts with advice, or give the task up."""
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"], lock=True)
        guard(project, task)
        action = {"escalation": task.key, "generation": task.generation, "attempt": task.attempt}
        found = latest_for_action(session, project.id, task.id, action)
        if not found or found.status in (ApprovalStatus.PENDING, ApprovalStatus.WITHDRAWN):
            request = request_approval(
                session, project, task, kind=ApprovalKind.ESCALATION, requested_by=AgentKey.MANAGER,
                title=f"{task.key} {task.title} still fails after {task.attempt} attempts",
                explanation=f"Approve to give it {project.max_attempts} more attempts. Your comment is passed on as advice. "
                f"Reject to give the task up.\n\nLast problems:\n{state.get('feedback', '')[:4000]}",
                action=action,
            )  # fmt: skip
            return {"route": "wait", "approval_id": str(request.id), "escalating": True}
        comment = last_comment(session, found.id)
        if found.status == ApprovalStatus.REJECTED:
            close_unfinished(
                session,
                project,
                task,
                TaskOutcome.FAILED,
                actor="owner",
                reason="given up after failed attempts",
            )
            return {"route": "end"}
        task.max_attempts = task.attempt + project.max_attempts
        task.attempt += 1
        _keep_checks(task, state["after_wait"])
        worker = state.get("worker") or task.agent_key
        _announce_retry(session, project, task, worker, "The owner allowed more attempts.")
        advice = f"Advice from the owner: {comment}\n\n" if comment else ""
        return {
            "route": state["after_wait"],
            "worker": worker,
            "feedback": advice + state.get("feedback", ""),
        }


def _wait(approval_id: str, then: str) -> TaskState:
    return {"route": "wait", "approval_id": approval_id, "after_wait": then, "escalating": False}


def announce_wait(state: TaskState) -> TaskState:
    with session_scope() as session:
        project, task = project_and_task(session, state["task_id"], lock=True)
        guard(project, task)
        task.active_agent = None
        set_status(
            session,
            project,
            task,
            TaskStatus.BLOCKED,
            actor=AgentKey.MANAGER,
            reason="waiting for the owner's decision",
        )
    return {}


def wait(state: TaskState) -> TaskState:
    """Only the interrupt: a node runs again from its start when the graph continues."""
    interrupt({"approval_id": state["approval_id"]})
    return {}


def _after_wait(state: TaskState) -> str:
    # An escalation is decided in `escalate` itself, and `after_wait` says where work continues then.
    return "escalate" if state.get("escalating") else state["after_wait"]


NODES = {
    "prepare": prepare, "work": work, "evidence": evidence, "review": review, "testing": testing, "audit": audit,
    "confirm": confirm, "integrate": integrate, "retry": retry, "retry_testing": retry_testing, "escalate": escalate,
}  # fmt: skip


def build(checkpointer):
    graph = StateGraph(TaskState)
    for name, node in NODES.items():
        graph.add_node(name, node)
        graph.add_conditional_edges(name, _route, [*NODES, "announce_wait", END])
    graph.add_node("announce_wait", announce_wait)
    graph.add_node("wait", wait)
    graph.add_edge(START, "prepare")
    graph.add_edge("announce_wait", "wait")
    graph.add_conditional_edges("wait", _after_wait, [*NODES])
    return graph.compile(checkpointer=checkpointer)


def _route(state: TaskState) -> str:
    return {"end": END, "wait": "announce_wait"}.get(state["route"], state["route"])


__all__ = ["Stopped", "build"]
