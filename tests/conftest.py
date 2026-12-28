"""Test configuration.

`postgres` tests run against TEST_DATABASE_URL, a database that they own and empty.
`docker` tests need the sandbox runner (RUNNER_URL, RUNNER_TOKEN).
"""

import os

import pytest

os.environ.setdefault("ENVIRONMENT", "test")
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
_worker = os.environ.get("PYTEST_XDIST_WORKER", "")
if TEST_DATABASE_URL:
    # Each process has its own database, also when two test runs overlap.
    _run = f"_{os.environ.get('PYTEST_XDIST_TESTRUNUID', '')[:6]}_{_worker}" if _worker else ""
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL + _run
RUNNER = bool(os.environ.get("RUNNER_URL"))


def pytest_collection_modifyitems(items):
    for item in items:
        if "docker" in item.keywords and not RUNNER:
            item.add_marker(pytest.mark.skip(reason="RUNNER_URL is not set"))
        if "postgres" in item.keywords and not TEST_DATABASE_URL:
            item.add_marker(pytest.mark.skip(reason="TEST_DATABASE_URL is not set"))


@pytest.fixture(scope="session")
def database():
    """This worker's own database, migrated from nothing."""
    import psycopg
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import make_url

    url = make_url(os.environ["DATABASE_URL"])
    assert "test" in url.database, "refusing to reset a database that is not a test database"
    plain = url.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    with psycopg.connect(plain, autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)')
        connection.execute(f'CREATE DATABASE "{url.database}"')
    command.upgrade(Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini")), "core@head")
    yield
    if _worker:
        with psycopg.connect(plain, autocommit=True) as connection:
            connection.execute(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)')


@pytest.fixture
def clean_database(database):
    from sqlalchemy import text

    from database.session import get_engine

    with get_engine().begin() as connection:
        connection.execute(text("TRUNCATE users, projects, agents, audit_logs CASCADE"))
