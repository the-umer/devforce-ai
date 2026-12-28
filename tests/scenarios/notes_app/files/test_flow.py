from app.main import app
from fastapi.testclient import TestClient


def test_note_lifecycle():
    client = TestClient(app)
    note = client.post("/notes", json={"title": "Temporary"}).json()
    assert client.delete(f"/notes/{note['id']}").status_code == 204
    assert client.get("/notes").json() == []
