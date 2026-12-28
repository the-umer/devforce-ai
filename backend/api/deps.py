from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.authentication.service import read_token
from database.models import Project, Task, User
from database.session import session_scope

COOKIE = "devforce_session"


def get_session() -> Iterator[Session]:
    with session_scope() as session:
        yield session


Db = Annotated[Session, Depends(get_session, scope="function")]


def current_user(session: Db, devforce_session: Annotated[str | None, Cookie()] = None) -> User:
    user = read_token(session, devforce_session) if devforce_session else None
    if not user:
        raise HTTPException(401, "Please sign in.")
    return user


Owner = Annotated[User, Depends(current_user)]


def own_project(session: Session, user: User, project_id: uuid.UUID, *, lock: bool = False) -> Project:
    query = select(Project).where(Project.id == project_id, Project.owner_id == user.id)
    project = session.scalar(query.with_for_update() if lock else query)
    if not project:
        raise HTTPException(404, "This project does not exist.")
    return project


def own_task(session: Session, user: User, task_id: uuid.UUID, *, lock: bool = False) -> tuple[Project, Task]:
    query = (
        select(Task)
        .join(Project, Project.id == Task.project_id)
        .where(Task.id == task_id, Project.owner_id == user.id)
    )
    task = session.scalar(query.with_for_update(of=Task) if lock else query)
    if not task:
        raise HTTPException(404, "This task does not exist.")
    return session.get_one(Project, task.project_id), task
