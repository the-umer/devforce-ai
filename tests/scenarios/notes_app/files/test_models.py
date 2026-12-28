from app.db import Session
from app.models import Note


def test_note_is_stored():
    with Session() as session:
        session.add(Note(title="First", body="text"))
        session.commit()
        assert session.query(Note).one().created_at is not None
