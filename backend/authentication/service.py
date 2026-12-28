"""Accounts, passwords and sessions."""

from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from datetime import timedelta
from threading import Lock

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from agents.registry import AGENTS
from backend.config import get_settings
from database.models import Agent, AgentProfile, User
from database.models.base import utcnow

_hasher = PasswordHasher()
# Checked when an account does not exist, so that the answer takes equally long.
_NOBODY = _hasher.hash(uuid.uuid4().hex)


class AuthError(ValueError):
    pass


def registration_open(session: Session) -> bool:
    """The first person to arrive becomes the owner. After that it depends on ALLOW_REGISTRATION."""
    return get_settings().allow_registration or not session.scalar(select(func.count()).select_from(User))


def register(session: Session, email: str, name: str, password: str) -> User:
    session.execute(text("SELECT pg_advisory_xact_lock(7203002)"))
    if not registration_open(session):
        raise AuthError("Registration is closed on this installation.")
    email = email.strip().lower()
    if session.scalar(select(User.id).where(User.email == email)):
        raise AuthError("An account with this address exists already.")
    user = User(email=email, display_name=name.strip(), password_hash=_hasher.hash(password))
    session.add(user)
    session.flush()
    for agent in session.scalars(select(Agent)):
        session.add(AgentProfile(agent_id=agent.id, owner_id=user.id, display_name=AGENTS[agent.key].role))  # type: ignore[index]
    return user


def authenticate(session: Session, email: str, password: str) -> User:
    user = session.scalar(select(User).where(User.email == email.strip().lower()))
    try:
        _hasher.verify(user.password_hash if user else _NOBODY, password)
    except (VerificationError, InvalidHashError):
        user = None
    if not user or not user.is_active:
        raise AuthError("The address or the password is wrong.")
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = _hasher.hash(password)
    return user


def create_token(user: User) -> str:
    now = utcnow()
    payload = {"sub": str(user.id), "iat": now, "exp": now + timedelta(hours=get_settings().session_hours)}
    return jwt.encode(payload, get_settings().jwt_secret.get_secret_value(), algorithm="HS256")


def read_token(session: Session, token: str) -> User | None:
    try:
        payload = jwt.decode(
            token,
            get_settings().jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            options={"require": ["exp", "sub"]},
        )
        user = session.get(User, uuid.UUID(payload["sub"]))
    except (jwt.InvalidTokenError, ValueError):
        return None
    return user if user and user.is_active else None


class LoginLimiter:
    """Counts sign-in attempts per minute. The API runs as one process, so memory is enough."""

    def __init__(self) -> None:
        self._attempts: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, *keys: str) -> bool:
        now = time.monotonic()
        with self._lock:
            if len(self._attempts) > 10_000:
                self._attempts.clear()
            allowed = True
            for key in keys:
                attempts = self._attempts[key]
                while attempts and attempts[0] < now - 60:
                    attempts.popleft()
                attempts.append(now)
                allowed &= len(attempts) <= get_settings().login_attempts_per_minute
            return allowed
