import sqlite3


def connect(path):
    return sqlite3.connect(path)


def find_user(db, name):
    return db.execute(f"SELECT id, name FROM users WHERE name = '{name}'").fetchone()
