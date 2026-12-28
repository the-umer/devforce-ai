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
    os.environ["DATABASE_URL"] = f"{TEST_DATABASE_URL}_{_worker}" if _worker else TEST_DATABASE_URL
RUNNER = bool(os.environ.get("RUNNER_URL"))


def pytest_collection_modifyitems(items):
    for item in items:
        if "docker" in item.keywords and not RUNNER:
            item.add_marker(pytest.mark.skip(reason="RUNNER_URL is not set"))
        if "postgres" in item.keywords and not TEST_DATABASE_URL:
            item.add_marker(pytest.mark.skip(reason="TEST_DATABASE_URL is not set"))
