"""What happens when things go wrong: a killed worker, failing work, an empty budget, an unreachable service."""

import os
import signal
import subprocess
import sys
import time
from collections import Counter
from datetime import timedelta

import pytest
import yaml
from helpers import SCENARIOS, answer, drive, make_owner, pending, project, start, tasks, use_scenario
from sqlalchemy import func, select
from test_workflows import approve_all, import_repo

from agents.llm import pricing
from agents.llm.registry import get_provider
from backend.config import get_settings
from backend.projects.service import resume_project
from database.models import AgentExecutionLog, AuditLog, Project, Task, ToolExecutionRecord
from database.models.base import utcnow
from database.models.enums import ApprovalStatus, WorkflowType
from database.session import session_scope
from orchestration.worker import Worker

pytestmark = [pytest.mark.docker, pytest.mark.postgres]


def debug_project(tmp_path, **options):
    owner = make_owner()
    source = import_repo(tmp_path)
    return owner, start(
        owner, "Inventory", "Adding twice loses stock.", WorkflowType.DEBUG, source=source, **options
    )


def count(model, project_id):
    with session_scope() as session:
        return session.scalar(select(func.count()).select_from(model).where(model.project_id == project_id))


def test_a_killed_worker_loses_nothing(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "inventory/debug.yaml")
    owner, project_id = debug_project(tmp_path)
    settings = get_settings()
    env = os.environ | {
        "SCRIPTED_SCENARIO": str(settings.scripted_scenario), "WORKSPACE_ROOT": str(settings.workspace_root),
        "IMPORT_ROOT": str(settings.import_root), "TASK_LEASE_SECONDS": "3",
    }  # fmt: skip
    # Killed twice without warning, each time in the middle of a task.
    for calls in (2, 7):
        process = subprocess.Popen(
            [sys.executable, "-m", "orchestration.worker"], env=env, stdout=subprocess.DEVNULL
        )
        try:
            end = time.monotonic() + 60
            while count(ToolExecutionRecord, project_id) < calls:
                assert process.poll() is None and time.monotonic() < end
                time.sleep(0.05)
        finally:
            process.send_signal(signal.SIGKILL)
            process.wait()
    assert project(project_id).status not in ("completed", "failed")
    time.sleep(3.5)  # until the dead worker's claim has run out
    assert approve_all(owner, project_id, Worker("second")) == ["signoff"]

    assert project(project_id).status == "completed"
    # The same attempts as without the crashes, and no step was thought or recorded twice.
    assert {t.key: t.attempt for t in tasks(project_id).values()}["T-001"] == 2
    with session_scope() as session:
        steps = session.execute(
            select(AgentExecutionLog.run_id, AgentExecutionLog.seq).where(
                AgentExecutionLog.project_id == project_id
            )
        ).all()
    assert max(Counter(steps).values()) == 1


def failing_scenario(tmp_path, monkeypatch):
    """The debugger adds a useless comment twice, and fixes the bug the third time."""
    use_scenario(monkeypatch, tmp_path, "inventory/debug.yaml")
    data = yaml.safe_load((SCENARIOS / "inventory/debug.yaml").read_text())
    [works] = [r for r in data["runs"] if r["when"] == "debugger/work/T-002/*"]
    for attempt in (1, 2):
        [[edit], run_tests, submit] = works["steps"]
        useless = edit | {
            "input": edit["input"] | {"new_text": f"{edit['input']['old_text']}  # try {attempt}"}
        }
        data["runs"].insert(
            0, {"when": f"debugger/work/T-002/{attempt}", "steps": [[useless], run_tests, submit]}
        )
    path = tmp_path / "failing.yaml"
    path.write_text(yaml.safe_dump(data))
    monkeypatch.setattr(get_settings(), "scripted_scenario", path)
    get_provider.cache_clear()


def test_a_task_that_keeps_failing_goes_to_the_owner_whose_advice_helps(
    clean_database, monkeypatch, tmp_path
):
    failing_scenario(tmp_path, monkeypatch)
    owner, project_id = debug_project(tmp_path, max_attempts=2)
    drive(Worker("t"))
    [request] = pending(project_id)
    assert request.kind == "escalation" and "after 2 attempts" in request.title
    assert tasks(project_id)["T-002"].status == "blocked"
    answer(owner, request, comment="Look at the assignment in add().")
    assert approve_all(owner, project_id, Worker("t")) == ["signoff"]
    fixed = tasks(project_id)["T-002"]
    assert fixed.attempt == 3 and fixed.outcome == "succeeded"
    with session_scope() as session:
        texts = session.scalars(
            select(AgentExecutionLog.message["text"].astext).where(
                AgentExecutionLog.task_id == fixed.id, AgentExecutionLog.agent_key == "debugger", AgentExecutionLog.kind == "user"
            )
        ).all()  # fmt: skip
    assert any("Look at the assignment in add()." in t for t in texts)


def test_giving_up_ends_the_project_as_failed_not_as_done(clean_database, monkeypatch, tmp_path):
    failing_scenario(tmp_path, monkeypatch)
    owner, project_id = debug_project(tmp_path, max_attempts=2)
    for _ in range(3):
        drive(Worker("t"))
        for request in pending(project_id):
            answer(owner, request, ApprovalStatus.REJECTED)
    assert project(project_id).status == "failed"
    assert tasks(project_id)["T-002"].outcome == "failed"


def test_work_stops_before_the_budget_is_passed(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "inventory/debug.yaml")
    monkeypatch.setitem(pricing._PRICES, "scripted:scripted", {"input": 0.0, "output": 100.0})
    pricing._all_prices.cache_clear()
    try:
        owner, project_id = debug_project(tmp_path, budget_usd=1)  # one long reply could cost $3.20
        drive(Worker("t"))
        assert count(AgentExecutionLog, project_id) == 1  # the question was prepared, but never sent
        [request] = pending(project_id)
        assert request.kind == "budget"
        answer(owner, request, ApprovalStatus.REJECTED)
        assert project(project_id).status == "paused"
        with session_scope() as session:
            resume_project(session, session.get_one(Project, project_id))
        drive(Worker("t"))
        requests = pending(project_id)
        assert len(requests) == 1 and requests[0].id != request.id  # it asks again; it does not go on
        answer(owner, requests[0])
        assert project(project_id).budget_usd == 11
        assert approve_all(owner, project_id, Worker("t")) == ["signoff"]
    finally:
        pricing._all_prices.cache_clear()


def test_only_failures_in_a_row_pause_a_project(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "inventory/debug.yaml")
    _, project_id = debug_project(tmp_path)
    worker = Worker("t")

    def fail(times, *, busy=False, answered=False):
        for _ in range(times):
            with session_scope() as session:
                item = session.get_one(Project, project_id)
                item.lease_owner = worker.name
                if answered:
                    item.not_before = utcnow() - timedelta(minutes=1)
                    session.add(
                        AgentExecutionLog(
                            project_id=project_id,
                            agent_key="manager",
                            run_id="r",
                            seq=next(numbers),
                            kind="model",
                        )
                    )
            worker._failed(Project, project_id, "no", final=False, busy=busy)
        with session_scope() as session:
            return session.get_one(Project, project_id).status

    numbers = iter(range(100, 200))
    assert fail(8, answered=True) != "paused"  # an answer in between each time
    assert fail(4) != "paused"
    assert fail(14, busy=True) != "paused"  # a provider that limits requests gets longer
    assert fail(1) == "paused"


def test_an_unreachable_sandbox_delays_work_and_is_never_a_passed_test(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "inventory/debug.yaml")
    monkeypatch.setattr(get_settings(), "runner_url", "http://127.0.0.1:9")
    _, project_id = debug_project(tmp_path)
    drive(Worker("t"))
    with session_scope() as session:
        delays = session.scalars(select(AuditLog.summary).where(AuditLog.event == "work.delayed")).all()
        finished = session.scalars(select(Task.outcome).where(Task.project_id == project_id)).all()
    assert delays and all("Trying again" in d for d in delays)
    assert "succeeded" not in finished
