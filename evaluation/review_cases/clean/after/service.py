import sqlite3


def connect(path):
    return sqlite3.connect(path)


def count_users(db):
    """Return how many users there are."""
    return db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
