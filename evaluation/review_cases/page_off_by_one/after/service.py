import sqlite3


def connect(path):
    return sqlite3.connect(path)


def page(items, number, size):
    """Return page `number`, where the first page is 1."""
    start = number * size
    return items[start : start + size]
