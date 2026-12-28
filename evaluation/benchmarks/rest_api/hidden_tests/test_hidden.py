import pytest


def convert(client, value, source, target):
    return client.get("/convert", params={"value": value, "from": source, "to": target})


@pytest.mark.parametrize(
    ("value", "source", "target", "expected"),
    [(100, "celsius", "fahrenheit", 212), (32, "fahrenheit", "celsius", 0), (0, "celsius", "kelvin", 273.15),
     (300, "kelvin", "fahrenheit", 80.33), (21.5, "celsius", "celsius", 21.5)],
)
def test_converts(client, value, source, target, expected):
    reply = convert(client, value, source, target)
    assert reply.status_code == 200
    assert reply.json()["value"] == pytest.approx(expected, abs=0.01) and reply.json()["unit"] == target


def test_unknown_unit(client):
    assert convert(client, 1, "celsius", "rankine").status_code == 422
    assert convert(client, 1, "x", "celsius").status_code == 422


@pytest.mark.parametrize(("value", "unit"), [(-274, "celsius"), (-460, "fahrenheit"), (-1, "kelvin")])
def test_below_absolute_zero(client, value, unit):
    assert convert(client, value, unit, "celsius").status_code == 422


def test_not_a_number(client):
    assert convert(client, "warm", "celsius", "kelvin").status_code == 422


def test_health(client):
    assert client.get("/health").status_code == 200
