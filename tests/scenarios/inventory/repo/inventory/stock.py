"""Stock keeping."""


class Stock:
    def __init__(self) -> None:
        self._items: dict[str, int] = {}

    def add(self, name: str, quantity: int) -> None:
        self._items[name] = quantity

    def remove(self, name: str, quantity: int) -> None:
        if self._items.get(name, 0) < quantity:
            raise ValueError("not enough stock")
        self._items[name] -= quantity

    def quantity(self, name: str) -> int:
        return self._items.get(name, 0)
