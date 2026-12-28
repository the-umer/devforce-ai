import os
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import ForeignKey, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

engine = create_engine(os.environ["DATABASE_URL"].replace("postgresql://", "postgresql+psycopg://", 1))
app = FastAPI()
hasher = PasswordHasher()
DUMMY = hasher.hash("nobody")


class Base(DeclarativeBase):
    pass


@app.get("/health")
def health():
    return {"status": "ok"}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str]


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(200))
    done: Mapped[bool] = mapped_column(default=False)


Base.metadata.create_all(engine)


class Credentials(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=200)


@app.post("/auth/register", status_code=201)
def register(data: Credentials):
    with Session(engine) as session:
        if session.scalar(select(User.id).where(User.email == data.email)):
            raise HTTPException(409)
        user = User(email=data.email, password_hash=hasher.hash(data.password))
        session.add(user)
        session.commit()
        return {"id": user.id, "email": user.email}


@app.post("/auth/login")
def login(data: Credentials):
    with Session(engine) as session:
        user = session.scalar(select(User).where(User.email == data.email))
        try:
            hasher.verify(user.password_hash if user else DUMMY, data.password)
        except VerificationError:
            user = None
        if not user:
            raise HTTPException(401)
        claims = {"sub": str(user.id), "exp": datetime.now(UTC) + timedelta(hours=1)}
        return {"access_token": jwt.encode(claims, os.environ["JWT_SECRET"], "HS256"), "token_type": "bearer"}


def current_user(authorization: str = Header(default="")) -> int:
    try:
        return int(jwt.decode(authorization.removeprefix("Bearer "), os.environ["JWT_SECRET"], ["HS256"])["sub"])
    except jwt.InvalidTokenError:
        raise HTTPException(401) from None


@app.get("/auth/me")
def me(user_id: int = Depends(current_user)):
    with Session(engine) as session:
        user = session.get(User, user_id)
        return {"id": user.id, "email": user.email}


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class TaskChange(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    done: bool | None = None


def show(t):
    return {"id": t.id, "title": t.title, "done": t.done}


def own(session, task_id, user_id):
    task = session.scalar(select(Task).where(Task.id == task_id, Task.owner_id == user_id))
    if not task:
        raise HTTPException(404)
    return task


@app.get("/tasks")
def tasks(user_id: int = Depends(current_user)):
    with Session(engine) as session:
        return [show(t) for t in session.scalars(select(Task).where(Task.owner_id == user_id).order_by(Task.id))]


@app.post("/tasks", status_code=201)
def create(data: TaskIn, user_id: int = Depends(current_user)):
    with Session(engine) as session:
        task = Task(owner_id=user_id, title=data.title)
        session.add(task)
        session.commit()
        return show(task)


@app.patch("/tasks/{task_id}")
def change(task_id: int, data: TaskChange, user_id: int = Depends(current_user)):
    with Session(engine) as session:
        task = own(session, task_id, user_id)
        for key, value in data.model_dump(exclude_none=True).items():
            setattr(task, key, value)
        session.commit()
        return show(task)


@app.delete("/tasks/{task_id}", status_code=204)
def delete(task_id: int, user_id: int = Depends(current_user)):
    with Session(engine) as session:
        session.delete(own(session, task_id, user_id))
        session.commit()
    return Response(status_code=204)
