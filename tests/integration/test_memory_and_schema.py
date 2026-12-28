import os
import uuid

import pytest
from helpers import make_owner, start

from backend.config import get_settings
from database.models import Task
from database.models.base import Base
from database.models.enums import TaskPhase
from database.session import get_engine, session_scope
from memory.agent_memory.lessons import recent_lessons, save_lesson
from memory.retrieval import store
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


@pytest.mark.skipif(not os.environ.get("TEST_QDRANT_URL"), reason="TEST_QDRANT_URL is not set")
def test_vector_search_is_scoped_and_can_be_rebuilt(two_projects, monkeypatch):
    """The embedding model is replaced by a small stand-in. Qdrant and its filters are real."""

    class Letters:
        def embed(self, texts):
            return [
                [float(t.lower().count(chr(97 + i % 26))) + 0.01 for i in range(store.SIZE)] for t in texts
            ]

    collection = f"test_{uuid.uuid4().hex}"
    monkeypatch.setattr(store, "COLLECTION", collection)
    monkeypatch.setattr(get_settings(), "qdrant_url", os.environ["TEST_QDRANT_URL"])
    monkeypatch.setattr(store, "get_embedder", Letters)
    store._qdrant.cache_clear()
    client = store._qdrant()
    assert client
    try:
        (anna, a), (ben, b) = two_projects
        with session_scope() as session:
            remember(session, anna, a, "code", "zebra", f"zzz zebra zoo {KEY}")
            remember(session, anna, a, "code", "apple", "aaa apple")
            remember(session, ben, b, "code", "secret zebra", "zzz zebra zoo of Ben")
        with session_scope() as session:
            assert [m.key for m in search(session, anna, a, "zzz zebra")] == ["zebra", "apple"]
            points = client.scroll(collection, limit=10, with_payload=True, with_vectors=False)[0]
            # The vector store holds no text at all, only numbers and the two IDs.
            assert len(points) == 3 and all(p.payload.keys() == {"owner_id", "project_id"} for p in points)
            client.delete(collection, [p.id for p in points])
            assert store.reindex(session) == 3
            assert search(session, ben, b, "zzz")[0].key == "secret zebra"
    finally:
        client.delete_collection(collection)
        store._qdrant.cache_clear()
