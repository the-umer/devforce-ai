"""Old export. Nothing uses it."""


def export(stock) -> str:
    return "\n".join(f"{k};{v}" for k, v in stock._items.items())
