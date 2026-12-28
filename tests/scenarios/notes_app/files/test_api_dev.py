from app.main import app
from fastapi.testclient import TestClient

client = TestClient(app)


def test_create_and_read_note():
    note = client.post("/notes", json={"title": "Milk", "body": "2 litres"}).json()
    assert client.get(f"/notes/{note['id']}").json()["title"] == "Milk"
