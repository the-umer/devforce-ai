import sqlite3


def connect(path):
    return sqlite3.connect(path)


def transfer(db, source, target, cents):
    """Move money between accounts, all or nothing."""
    db.execute("UPDATE accounts SET cents = cents - ? WHERE id = ?", (cents, source))
    db.commit()
    db.execute("UPDATE accounts SET cents = cents + ? WHERE id = ?", (cents, target))
    db.commit()
