import uuid

import pytest


@pytest.fixture
def person():
    return {"name": "Ada", "email": f"{uuid.uuid4().hex}@example.com", "phone": "123"}


def test_create_read_replace_delete(client, person):
    made = client.post("/contacts", json=person)
    assert made.status_code == 201
    url = f"/contacts/{made.json()['id']}"
    assert client.get(url).json()["email"] == person["email"]
    assert client.put(url, json=person | {"name": "Ada L."}).json()["name"] == "Ada L."
    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == 404


def test_missing_contact(client, person):
    assert client.get("/contacts/999999").status_code == 404
    assert client.put("/contacts/999999", json=person).status_code == 404
    assert client.delete("/contacts/999999").status_code == 404


@pytest.mark.parametrize("change", [{"name": ""}, {"name": "x" * 101}, {"email": "nope"}, {"email": None}])
def test_invalid_input(client, person, change):
    assert client.post("/contacts", json=person | change).status_code == 422


def test_email_is_unique(client, person):
    client.post("/contacts", json=person)
    assert client.post("/contacts", json=person).status_code == 409
    other = client.post("/contacts", json=person | {"email": f"{uuid.uuid4().hex}@example.com"}).json()
    assert client.put(f"/contacts/{other['id']}", json=person).status_code == 409


def test_list_is_sorted_and_searchable(client, person):
    tag = uuid.uuid4().hex[:8]
    for name in (f"Zed {tag}", f"Bob {tag}", f"100% {tag}"):
        client.post("/contacts", json={"name": name, "email": f"{uuid.uuid4().hex}@example.com"})
    found = [c["name"] for c in client.get("/contacts", params={"search": tag.upper()}).json()]
    assert len(found) == 3 and found.index(f"Bob {tag}") < found.index(f"Zed {tag}")
    assert client.get("/contacts", params={"search": f"% {tag}"}).json() == [
        c for c in client.get("/contacts").json() if f"% {tag}" in c["name"]
    ]
