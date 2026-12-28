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
