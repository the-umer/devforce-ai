import sqlite3


def connect(path):
    return sqlite3.connect(path)


def read_invoice(db, user_id, invoice_id):
    """Return the user's invoice, or None."""
    return db.execute("SELECT id, total FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
