import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("JWT_SECRET", "hidden-test-secret-of-sufficient-length")
os.environ.setdefault("SECRET_KEY", "hidden-test-secret-of-sufficient-length")
if (ROOT / "alembic.ini").exists():
    subprocess.run(["alembic", "upgrade", "head"], cwd=ROOT, check=True)


@pytest.fixture(scope="session")
def make_client():
    from fastapi.testclient import TestClient

    from app.main import app

    return lambda: TestClient(app)


@pytest.fixture
def client(make_client):
    with make_client() as client:
        yield client
