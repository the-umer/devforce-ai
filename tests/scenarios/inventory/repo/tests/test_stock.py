import pytest
from inventory.stock import Stock


def test_add_and_remove():
    stock = Stock()
    stock.add("bolt", 5)
    stock.remove("bolt", 2)
    assert stock.quantity("bolt") == 3


def test_cannot_remove_more_than_there_is():
    with pytest.raises(ValueError):
        Stock().remove("bolt", 1)


def test_known_old_failure():
    assert Stock().quantity("bolt") is None
