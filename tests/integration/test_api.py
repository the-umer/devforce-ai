"""The HTTP interface: sign-in, ownership, decisions and the live stream."""

import uuid

import pytest
from fastapi.testclient import TestClient

from backend.api import auth
from backend.approvals.service import request_approval
from backend.config import get_settings
from backend.tasks.service import create_task
from database.models import Project, Task
from database.models.enums import ApprovalKind, TaskOutcome
from database.session import session_scope

pytestmark = pytest.mark.postgres
PERSON = {"email": "owner@example.com", "password": "correct horse battery", "display_name": "Owner"}
NEW = {"name": "Notes", "request": "Build a service that stores notes."}


@pytest.fixture
def api(clean_database, monkeypatch, tmp_path):
    from backend.api.app import app

    monkeypatch.setattr(get_settings(), "import_root", tmp_path / "imports")
    monkeypatch.setattr(get_settings(), "workspace_root", tmp_path / "work")
    monkeypatch.setattr(get_settings(), "allow_registration", False)
    monkeypatch.setattr(auth, "limiter", auth.LoginLimiter())
    with TestClient(app, base_url="http://test") as client:
        yield client


@pytest.fixture
def owner(api):
    assert api.post("/api/v1/auth/register", json=PERSON).status_code == 201
    return api


def other_person(monkeypatch):
    from backend.api.app import app

    monkeypatch.setattr(get_settings(), "allow_registration", True)
    client = TestClient(app, base_url="http://test")
    person = PERSON | {"email": "other@example.com"}
    assert client.post("/api/v1/auth/register", json=person).status_code == 201
    return client


def test_every_route_needs_sign_in(api):
    open_routes = {
        "/api/v1/auth/status",
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
    }
    some_id = str(uuid.uuid4())
    checked = 0
    for path, methods in api.get("/api/openapi.json").json()["paths"].items():
        if path in open_routes or not path.startswith("/api/v1"):
            continue
        url = path
        for name, value in {"{action}": "pause", "{key}": "manager"}.items():
            url = url.replace(name, value)
        while "{" in url:
            url = url[: url.index("{")] + some_id + url[url.index("}") + 1 :]
        for method in methods:
            assert api.request(method, url, json={}).status_code == 401, (method, path)
            checked += 1
    assert checked > 30


def test_registration_closes_after_the_first_account(owner):
    assert owner.get("/api/v1/auth/status").json() == {"registration_open": False}
    again = PERSON | {"email": "second@example.com"}
    assert owner.post("/api/v1/auth/register", json=again).status_code == 409


def test_session_cookie_is_protected(api):
    header = api.post("/api/v1/auth/register", json=PERSON).headers["set-cookie"].lower()
    assert "httponly" in header and "samesite=strict" in header


def test_wrong_password_and_rate_limit(owner):
    wrong = {"email": PERSON["email"], "password": "nope"}
    codes = [owner.post("/api/v1/auth/login", json=wrong).status_code for _ in range(12)]
    assert codes[0] == 401 and codes[-1] == 429


def test_forged_token_is_refused(owner):
    import jwt

    owner.cookies.clear()
    forged = jwt.encode(
        {"sub": str(uuid.uuid4()), "exp": 9999999999},
        "another-secret-of-enough-length-000",
        algorithm="HS256",
    )
    owner.cookies.set("devforce_session", forged)
    assert owner.get("/api/v1/projects").status_code == 401


def test_other_people_cannot_see_or_change_anything(owner, monkeypatch):
    project_id = owner.post("/api/v1/projects", json=NEW).json()["id"]
    with session_scope() as session:
        project = session.get_one(Project, uuid.UUID(project_id))
        task = create_task(
            session,
            project,
            [],
            title="A",
            description="b",
            agent_key="backend_developer",
            phase="implementation",
            gate="code",
        )
        request = request_approval(
            session,
            project,
            None,
            kind=ApprovalKind.PLAN,
            requested_by="manager",
            title="Plan",
            explanation="",
            action={"plan": 1},
        )
        task_id, request_id, digest = str(task.id), str(request.id), request.action_hash
    stranger = other_person(monkeypatch)
    base = f"/api/v1/projects/{project_id}"
    for path in (base, f"{base}/files", f"{base}/memory", f"{base}/download", f"{base}/diff", f"/api/v1/tasks/{task_id}",
                 f"/api/v1/tasks/{task_id}/steps", f"/api/v1/tasks?project_id={project_id}", f"/api/v1/messages?project_id={project_id}"):  # fmt: skip
        assert stranger.get(path).status_code == 404, path
    for path in (f"{base}/cancel", f"{base}/github/pull-request", f"/api/v1/tasks/{task_id}/pause"):
        assert stranger.post(path).status_code == 404, path
    decision = {"decision": "approved", "comment": "", "action_hash": digest}
    assert stranger.post(f"/api/v1/approvals/{request_id}/decision", json=decision).status_code == 409
    for path in ("projects", "tasks", "approvals", "messages", "reviews", "test-reports"):
        assert stranger.get(f"/api/v1/{path}").json() == [], path
    assert stranger.get("/api/v1/metrics").json()["projects_total"] == 0
    assert all(e["event"].startswith("user.") for e in stranger.get("/api/v1/activity").json())
    # And the owner can.
    assert owner.post(f"/api/v1/approvals/{request_id}/decision", json=decision).json() == {
        "status": "approved"
    }
    assert owner.post(f"/api/v1/approvals/{request_id}/decision", json=decision).status_code == 409


def test_a_decision_must_match_what_was_shown(owner):
    project_id = owner.post("/api/v1/projects", json=NEW).json()["id"]
    with session_scope() as session:
        project = session.get_one(Project, uuid.UUID(project_id))
        request_id = request_approval(
            session,
            project,
            None,
            kind=ApprovalKind.ACTION,
            requested_by="manager",
            title="x",
            explanation="",
            action={"a": 1},
        ).id
    url = f"/api/v1/approvals/{request_id}/decision"
    assert owner.post(url, json={"decision": "approved", "action_hash": "0" * 64}).status_code == 409


def test_import_cannot_leave_the_import_folder(owner, tmp_path):
    (tmp_path / "imports/good").mkdir(parents=True)
    (tmp_path / "secret").mkdir()
    (tmp_path / "imports/link").symlink_to(tmp_path / "secret")
    codes = {}
    for path in ("good", "../secret", "link", "/etc", "", "."):
        data = NEW | {"workflow": "debug", "source": {"type": "folder", "path": path}}
        codes[path] = owner.post("/api/v1/projects", json=data).status_code
    assert codes == {"good": 201, "../secret": 400, "link": 400, "/etc": 400, "": 400, ".": 400}


def test_pause_resume_cancel_and_retry(owner):
    project_id = owner.post("/api/v1/projects", json=NEW).json()["id"]
    base = f"/api/v1/projects/{project_id}"
    with session_scope() as session:
        project = session.get_one(Project, uuid.UUID(project_id))
        task_id = create_task(
            session,
            project,
            [],
            title="A",
            description="b",
            agent_key="backend_developer",
            phase="implementation",
            gate="code",
        ).id
    task = f"/api/v1/tasks/{task_id}"
    assert owner.post(f"{task}/pause").json()["paused"] is True
    assert owner.post(f"{task}/pause").status_code == 409
    assert owner.post(f"{task}/resume").json()["paused"] is False
    assert owner.post(f"{task}/reassign", json={"agent": "code_reviewer"}).status_code == 409
    assert owner.post(f"{task}/reassign", json={"agent": "debugger"}).json()["agent_key"] == "debugger"
    assert owner.post(f"{task}/retry", json={}).status_code == 409
    assert owner.post(f"{task}/cancel").json()["outcome"] == "cancelled"
    retried = owner.post(f"{task}/retry", json={"instructions": "Use fewer files."}).json()
    assert retried["status"] == "pending" and "Use fewer files." in retried["description"]
    assert owner.post(f"{base}/pause").json()["status"] == "paused"
    assert owner.post(f"{base}/resume").json()["status"] == "planning"
    assert owner.post(f"{base}/cancel").json()["status"] == "cancelled"
    assert owner.post(f"{base}/resume").status_code == 409
    with session_scope() as session:
        assert session.get_one(Task, task_id).outcome == TaskOutcome.CANCELLED


def test_agents_can_be_renamed_and_restricted_but_not_extended(owner):
    agents = {a["key"]: a for a in owner.get("/api/v1/agents").json()}
    assert len(agents) == 12
    change = {"display_name": "Bea", "tools": {"run_command": False}}
    assert owner.patch("/api/v1/agents/backend_developer", json=change).status_code == 200
    changed = {a["key"]: a for a in owner.get("/api/v1/agents").json()}["backend_developer"]
    assert changed["display_name"] == "Bea" and changed["role"] == agents["backend_developer"]["role"]
    assert {t["name"] for t in changed["tools"] if not t["allowed"]} == {"run_command"}
    assert owner.patch("/api/v1/agents/manager", json={"tools": {"run_command": True}}).status_code == 400

    from tools.gateway import allowed_tools

    assert "run_command" not in allowed_tools("backend_developer")


def test_new_owner_starts_with_zero_metrics(owner):
    numbers = owner.get("/api/v1/metrics").json()
    assert numbers["average_task_seconds"] is None
    assert all(v == 0 for k, v in numbers.items() if k != "average_task_seconds")


def test_events_are_streamed_in_order_and_resume(owner):
    from backend.api.overview import _new_events
    from database.models import User

    start = (0, 0)
    owner.post("/api/v1/projects", json=NEW)
    with session_scope() as session:
        user_id = session.query(User.id).scalar()
    events = _new_events(user_id, start)
    assert [e[0] for e in events] == sorted(e[0] for e in events)
    assert any('"project.created"' in data for _, data in events)
    assert _new_events(user_id, events[-1][0]) == []
    assert _new_events(user_id, events[0][0]) == events[1:]
