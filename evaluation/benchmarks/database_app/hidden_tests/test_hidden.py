from concurrent.futures import ThreadPoolExecutor

import pytest


@pytest.fixture
def world(client):
    a, b = (client.post("/warehouses", json={"name": n}).json()["id"] for n in ("A", "B"))
    product = client.post("/products", json={"name": "Bolt"}).json()["id"]
    assert client.post("/stock", json={"warehouse_id": a, "product_id": product, "quantity": 10}).status_code == 201
    return a, b, product


def stock(client, warehouse):
    return {s["product_id"]: s["quantity"] for s in client.get(f"/warehouses/{warehouse}/stock").json()}


def move(client, world, quantity, **change):
    a, b, product = world
    data = {"product_id": product, "from_warehouse_id": a, "to_warehouse_id": b, "quantity": quantity} | change
    return client.post("/transfers", json=data).status_code


def test_transfer(client, world):
    assert move(client, world, 4) == 201
    assert stock(client, world[0]) == {world[2]: 6} and stock(client, world[1]) == {world[2]: 4}


def test_adding_twice_sums(client, world):
    client.post("/stock", json={"warehouse_id": world[0], "product_id": world[2], "quantity": 5})
    assert stock(client, world[0]) == {world[2]: 15}


def test_too_much_changes_nothing(client, world):
    assert move(client, world, 11) == 409
    assert stock(client, world[0]) == {world[2]: 10} and stock(client, world[1]) == {}


def test_empty_stock_is_not_listed(client, world):
    assert move(client, world, 10) == 201
    assert stock(client, world[0]) == {}


def test_invalid_requests(client, world):
    assert move(client, world, 0) == 422 and move(client, world, -1) == 422
    assert move(client, world, 1, to_warehouse_id=world[0]) == 422
    assert move(client, world, 1, product_id=999999) == 404
    assert move(client, world, 1, from_warehouse_id=999999) == 404
    assert client.get("/warehouses/999999/stock").status_code == 404


def test_simultaneous_transfers(client, world):
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: move(client, world, 3), range(8)))
    assert codes.count(201) == 3 and set(codes) == {201, 409}
    assert stock(client, world[0]) == {world[2]: 1} and stock(client, world[1]) == {world[2]: 9}
