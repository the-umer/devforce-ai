import uuid

import pytest
from helpers import make_owner, start

from backend.config import get_settings
from database.models import Task
from database.models.base import Base
from database.models.enums import TaskPhase
from database.session import get_engine, session_scope
from memory.agent_memory.lessons import recent_lessons, save_lesson
from memory.retrieval.store import remember, search

pytestmark = pytest.mark.postgres
KEY = "sk-ant-" + "x" * 40


@pytest.fixture
def two_projects(clean_database, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "workspace_root", tmp_path)
    anna, ben = make_owner(), make_owner()
    return (anna, start(anna, "A", "Anna's project request")), (ben, start(ben, "B", "Ben's project request"))


def test_project_memory_stays_in_its_project(two_projects):
    (anna, a), (ben, b) = two_projects
    with session_scope() as session:
        remember(session, anna, a, "decision", "invoices", "Invoices are numbered per year.")
    with session_scope() as session:
        assert [m.key for m in search(session, anna, a, "how are invoices numbered")] == ["invoices"]
        assert not search(session, ben, b, "invoices")
        # Knowing the other project's ID is not enough, nor is owning a different project.
        assert not search(session, ben, a, "invoices") and not search(session, anna, b, "invoices")


def test_credentials_are_not_remembered(two_projects):
    (anna, a), _ = two_projects
    with session_scope() as session:
        remember(session, anna, a, "code", "config", f"The service calls the API with {KEY}.")
        task = Task(id=uuid.uuid4(), project_id=a, key="T-1", title="t", description="d", phase=TaskPhase.QUALITY, gate="code",
                    agent_key="debugger")  # fmt: skip
        session.add(task)
        session.flush()
        save_lesson(session, anna, "debugger", task, f"Use {KEY}")
    with session_scope() as session:
        [found] = search(session, anna, a, "service config")
        assert KEY not in found.content and "removed" in found.content
        assert KEY not in recent_lessons(session, anna, "debugger")[0]


def test_lessons_belong_to_one_owner_and_one_agent(two_projects):
    (anna, a), (ben, _) = two_projects
    with session_scope() as session:
        task = Task(id=uuid.uuid4(), project_id=a, key="T-1", title="t", description="d", phase=TaskPhase.QUALITY, gate="code",
                    agent_key="debugger")  # fmt: skip
        session.add(task)
        session.flush()
        save_lesson(session, anna, "debugger", task, "Check the time zone.")
        session.flush()
        assert recent_lessons(session, anna, "debugger") == ["Check the time zone."]
        assert not recent_lessons(session, ben, "debugger") and not recent_lessons(session, anna, "architect")


def test_migrations_and_models_agree(database):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    with get_engine().connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        differences = [d for d in compare_metadata(context, Base.metadata) if "alembic_version" not in str(d)]
    assert differences == []
