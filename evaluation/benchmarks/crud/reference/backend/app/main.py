import os

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import ForeignKey, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

engine = create_engine(os.environ["DATABASE_URL"].replace("postgresql://", "postgresql+psycopg://", 1))
app = FastAPI()


class Base(DeclarativeBase):
    pass


@app.get("/health")
def health():
    return {"status": "ok"}


class Contact(Base):
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(320), unique=True)
    phone: Mapped[str | None]


Base.metadata.create_all(engine)


class ContactIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone: str | None = None


def show(c):
    return {"id": c.id, "name": c.name, "email": c.email, "phone": c.phone}


def check_email(session, email, own=None):
    if session.scalar(select(Contact.id).where(Contact.email == email, Contact.id != (own or 0))):
        raise HTTPException(409)


def load(session, contact_id):
    return session.get(Contact, contact_id) or missing()


def missing():
    raise HTTPException(404)


@app.get("/contacts")
def list_contacts(search: str = ""):
    with Session(engine) as session:
        query = select(Contact).where(Contact.name.icontains(search, autoescape=True)).order_by(Contact.name)
        return [show(c) for c in session.scalars(query)]


@app.post("/contacts", status_code=201)
def create(data: ContactIn):
    with Session(engine) as session:
        check_email(session, data.email)
        contact = Contact(**data.model_dump())
        session.add(contact)
        session.commit()
        return show(contact)


@app.get("/contacts/{contact_id}")
def read(contact_id: int):
    with Session(engine) as session:
        return show(load(session, contact_id))


@app.put("/contacts/{contact_id}")
def replace(contact_id: int, data: ContactIn):
    with Session(engine) as session:
        contact = load(session, contact_id)
        check_email(session, data.email, contact_id)
        for key, value in data.model_dump().items():
            setattr(contact, key, value)
        session.commit()
        return show(contact)


@app.delete("/contacts/{contact_id}", status_code=204)
def delete(contact_id: int):
    with Session(engine) as session:
        session.delete(load(session, contact_id))
        session.commit()
    return Response(status_code=204)
