from app.db import Session
from app.models import Note
from fastapi import FastAPI, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

app = FastAPI(title="Notes")


class NoteInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=10000)


class NoteOutput(NoteInput):
    model_config = ConfigDict(from_attributes=True)
    id: int


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/notes")
def list_notes() -> list[NoteOutput]:
    with Session() as session:
        rows = session.scalars(select(Note).order_by(Note.id.desc())).all()
        return [NoteOutput.model_validate(row) for row in rows]


@app.post("/notes", status_code=201)
def create_note(data: NoteInput) -> NoteOutput:
    with Session() as session:
        note = Note(title=data.title, body=data.body)
        session.add(note)
        session.commit()
        return NoteOutput.model_validate(note)


@app.get("/notes/{note_id}")
def read_note(note_id: int) -> NoteOutput:
    with Session() as session:
        return NoteOutput.model_validate(session.get_one(Note, note_id))


@app.delete("/notes/{note_id}", status_code=204)
def delete_note(note_id: int) -> Response:
    with Session() as session:
        session.delete(session.get_one(Note, note_id))
        session.commit()
    return Response(status_code=204)
