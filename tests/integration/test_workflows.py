"""The three workflows from start to delivery. Only the model's replies are scripted."""

import shutil
import subprocess
from collections import Counter

import pytest
from helpers import SCENARIOS, answer, drive, make_owner, pending, project, start, tasks, use_scenario
from sqlalchemy import select

from database.models import (
    AgentMemory,
    AgentMessage,
    AuditLog,
    CodeReviewReport,
    TestReport,
    ToolExecutionRecord,
)
from database.models.enums import ApprovalStatus, WorkflowType
from database.session import session_scope
from orchestration.worker import Worker
from tools.git.repository import ProjectRepo

pytestmark = [pytest.mark.docker, pytest.mark.postgres]


def approve_all(owner, project_id, worker, comment="Yes", rounds=8):
    """Approve whatever comes up. Returns the kinds of requests that were made."""
    kinds = []
    for _ in range(rounds):
        drive(worker)
        requests = pending(project_id)
        if not requests:
            return kinds
        for request in requests:
            assert request.kind != "escalation", request.explanation
            kinds.append(request.kind)
            answer(owner, request, comment=comment)
    raise AssertionError("the project did not finish")


def rows(model, project_id):
    with session_scope() as session:
        return list(session.scalars(select(model).where(model.project_id == project_id)))


def test_new_application(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "notes_app/scenario.yaml")
    owner = make_owner()
    project_id = start(owner, "Notes", "Build a small service to store notes.")
    assert approve_all(owner, project_id, Worker("t")) == ["plan", "signoff"]

    done = project(project_id)
    assert done.status == "completed" and done.final_report["passed"]
    board = tasks(project_id)
    assert {t.status for t in board.values()} == {"completed"}
    assert all(t.completion_evidence["passed"] for t in board.values())
    # Attempt 1 was rejected in review, attempt 2 failed a QA test, attempt 3 was the debugger's.
    assert board["T-004"].attempt == 3 and board["T-004"].result["worker"] == "debugger"
    # A security finding was fixed, and an endpoint that does not exist was removed from the README.
    assert board["T-006"].attempt == 2 and board["T-008"].attempt == 2

    reviews = Counter((r.kind, r.decision) for r in rows(CodeReviewReport, project_id))
    assert reviews["code", "rejected"] == 1 and reviews["security", "rejected"] == 1
    reports = rows(TestReport, project_id)
    assert {r.state for r in reports if r.trigger == "validation"} == {"passed"}
    assert any(r.state == "failed" and r.trigger == "testing_gate" for r in reports)

    calls = rows(ToolExecutionRecord, project_id)
    refused = {(c.agent_key, c.tool) for c in calls if c.decision == "denied"}
    assert refused == {("backend_developer", "write_file"), ("backend_developer", "run_command")}
    messages = rows(AgentMessage, project_id)
    assert all("manager" in (m.sender_agent_id, m.receiver_agent_id) for m in messages)
    assert {
        "TASK_ASSIGNMENT", "TASK_ACCEPTED", "PROGRESS_UPDATE", "TASK_COMPLETED", "TASK_FAILED", "REVIEW_REQUEST",
        "REVIEW_FEEDBACK", "TASK_REASSIGNMENT", "HUMAN_APPROVAL_REQUIRED",
    } <= {m.message_type for m in messages}  # fmt: skip
    workers = {c.agent_key for c in calls} | {m.sender_agent_id for m in messages}
    assert len(workers - {"owner"}) == 11  # everyone but the frontend developer, who had no task here
    assert any("Strip text" in m.content for m in rows(AgentMemory, project_id))

    repo = ProjectRepo.for_project(project_id)
    main = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", "main"],
        cwd=repo.bare,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert {"backend/app/main.py", "backend/Dockerfile", "docs/requirements/SRS.md", "README.md",
            "docs/security/SECURITY_REVIEW.md"} <= set(main)  # fmt: skip


def import_repo(tmp_path, name="inventory"):
    shutil.copytree(SCENARIOS / name / "repo", tmp_path / "imports" / name)
    return {"type": "folder", "path": name}


def test_feature_in_existing_repository(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "inventory/modify.yaml")
    owner = make_owner()
    project_id = start(
        owner, "Inventory", "Add a low stock list.", WorkflowType.MODIFY_REPO, source=import_repo(tmp_path)
    )
    assert approve_all(owner, project_id, Worker("t")) == ["clarification", "plan", "action", "signoff"]

    done = project(project_id)
    assert done.status == "completed"
    assert "Answer: Yes" in done.request
    # The test that failed before is still reported as failing, and is not held against the change.
    assert done.source["baseline"]["pytest:."]["failed"] == ["tests.test_stock::test_known_old_failure"]
    assert done.final_report["suites"][0]["failed"] == 1
    assert set(done.final_report["changed_files"]) == {
        "README.md", "docs/architecture/ARCHITECTURE.md", "docs/architecture/decisions/001-method-on-stock.md",
        "docs/requirements/SRS.md", "docs/security/SECURITY_REVIEW.md", "inventory/legacy_export.py", "inventory/stock.py",
        "tests/test_low.py", "tests/test_low_after_removal.py",
    }  # fmt: skip
    # The owner's own folder is a source, never a workplace.
    assert (tmp_path / "imports/inventory/inventory/legacy_export.py").exists()


def test_refused_deletion_is_not_carried_out(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "inventory/modify.yaml")
    owner = make_owner()
    project_id = start(
        owner, "Inventory", "Add a low stock list.", WorkflowType.MODIFY_REPO, source=import_repo(tmp_path)
    )
    worker = Worker("t")
    for _ in range(3):
        drive(worker)
        (request,) = pending(project_id)
        refuse = request.kind == "action"
        answer(owner, request, ApprovalStatus.REJECTED if refuse else ApprovalStatus.APPROVED, "Keep it")
    drive(worker)
    assert (ProjectRepo.for_project(project_id).integration / "inventory/legacy_export.py").exists()
    (deletion,) = [c for c in rows(ToolExecutionRecord, project_id) if c.tool == "delete_file"]
    assert deletion.decision == "denied" and "Keep it" in deletion.result["content"]


def test_bug_fix(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "inventory/debug.yaml")
    owner = make_owner()
    project_id = start(
        owner, "Inventory", "Adding twice loses stock.", WorkflowType.DEBUG, source=import_repo(tmp_path)
    )
    assert approve_all(owner, project_id, Worker("t")) == ["signoff"]
    board = tasks(project_id)
    # The first reproduction test passed on the broken code, so it proved nothing and was sent back.
    assert board["T-001"].attempt == 2
    done = project(project_id)
    assert (
        done.status == "completed"
        and "assigned the new quantity" in done.final_report["resolution"]["root_cause"]
    )
    with session_scope() as session:
        failed = session.scalars(select(AuditLog.summary).where(AuditLog.event == "gate.failed")).all()
    assert failed == ["T-001 evidence: test_adding_twice_sums runs and fails"]


def test_frontend_developer(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "shop_page/modify.yaml")
    owner = make_owner()
    source = import_repo(tmp_path, "shop_page")
    project_id = start(owner, "Shop", "Show reduced prices.", WorkflowType.MODIFY_REPO, source=source)
    assert approve_all(owner, project_id, Worker("t")) == ["plan", "signoff"]
    task = tasks(project_id)["T-003"]
    assert task.agent_key == "frontend_developer" and task.outcome == "succeeded" and task.attempt == 2
    with session_scope() as session:
        failed = session.scalars(select(AuditLog.summary).where(AuditLog.event == "gate.failed")).all()
    assert failed == ["T-003 evidence: Type check in frontend"]
    assert [s["suite"] for s in project(project_id).final_report["suites"]] == ["vitest:frontend"]
