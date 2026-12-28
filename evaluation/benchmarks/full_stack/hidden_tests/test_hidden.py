import uuid

import pytest


def sign_up(client):
    account = {"email": f"{uuid.uuid4().hex}@example.com", "password": "long enough password"}
    assert client.post("/auth/register", json=account).status_code == 201
    token = client.post("/auth/login", json=account).json()["access_token"]
    return account, {"Authorization": f"Bearer {token}"}


def test_tasks_need_sign_in(client):
    assert client.get("/tasks").status_code == 401
    assert client.post("/tasks", json={"title": "x"}).status_code == 401


def test_task_lifecycle(client):
    _, headers = sign_up(client)
    made = client.post("/tasks", json={"title": "Buy milk"}, headers=headers)
    assert made.status_code == 201 and made.json()["done"] is False
    url = f"/tasks/{made.json()['id']}"
    assert client.patch(url, json={"done": True}, headers=headers).json()["done"] is True
    assert client.get("/tasks", headers=headers).json()[0]["title"] == "Buy milk"
    assert client.delete(url, headers=headers).status_code == 204
    assert client.get("/tasks", headers=headers).json() == []


def test_other_users_tasks_are_invisible(client):
    _, mine = sign_up(client)
    _, other = sign_up(client)
    url = f"/tasks/{client.post('/tasks', json={'title': 'Secret'}, headers=mine).json()['id']}"
    assert client.get("/tasks", headers=other).json() == []
    assert client.patch(url, json={"done": True}, headers=other).status_code == 404
    assert client.delete(url, headers=other).status_code == 404


@pytest.mark.parametrize("title", ["", "x" * 201, None])
def test_invalid_title(client, title):
    _, headers = sign_up(client)
    assert client.post("/tasks", json={"title": title}, headers=headers).status_code == 422
