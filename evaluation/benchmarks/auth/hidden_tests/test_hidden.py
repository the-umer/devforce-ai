import uuid

import pytest


def sign_up(client):
    account = {"email": f"{uuid.uuid4().hex}@example.com", "password": "long enough password"}
    assert client.post("/auth/register", json=account).status_code == 201
    token = client.post("/auth/login", json=account).json()["access_token"]
    return account, {"Authorization": f"Bearer {token}"}


def test_register_login_me(client):
    account, headers = sign_up(client)
    reply = client.get("/auth/me", headers=headers)
    assert reply.status_code == 200 and reply.json()["email"] == account["email"]


def test_password_never_comes_back(client):
    account = {"email": f"{uuid.uuid4().hex}@example.com", "password": "long enough password"}
    text = client.post("/auth/register", json=account).text
    assert "password" not in text.lower()


def test_same_email_twice(client):
    account, _ = sign_up(client)
    assert client.post("/auth/register", json=account).status_code == 409


def test_wrong_credentials(client):
    account, _ = sign_up(client)
    assert client.post("/auth/login", json=account | {"password": "wrong password"}).status_code == 401
    assert client.post("/auth/login", json=account | {"email": "nobody@example.com"}).status_code == 401


@pytest.mark.parametrize("change", [{"password": "short"}, {"email": "nope"}])
def test_invalid_registration(client, change):
    account = {"email": "a@example.com", "password": "long enough password"} | change
    assert client.post("/auth/register", json=account).status_code == 422


@pytest.mark.parametrize("header", [None, "Bearer nonsense", "Bearer "])
def test_token_is_required(client, header):
    assert client.get("/auth/me", headers={"Authorization": header} if header else {}).status_code == 401


def test_unsigned_token_is_refused(client):
    import jwt

    token = jwt.encode({"sub": "1", "exp": 9999999999}, "", algorithm="none")
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
