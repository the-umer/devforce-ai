from app.main import app
from fastapi.testclient import TestClient

client = TestClient(app)


def test_create_note_returns_201():
    assert client.post("/notes", json={"title": "Milk"}).status_code == 201


def test_create_note_rejects_blank_title():
    assert client.post("/notes", json={"title": "   "}).status_code == 422


def test_missing_note_is_404():
    assert client.get("/notes/999").status_code == 404
    assert client.delete("/notes/999").status_code == 404


def test_list_notes_newest_first():
    for title in ("one", "two"):
        client.post("/notes", json={"title": title})
    assert [n["title"] for n in client.get("/notes").json()] == ["two", "one"]
