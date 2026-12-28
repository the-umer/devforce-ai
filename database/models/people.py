from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from database.models.base import Base, IdMixin, TimestampMixin


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(default=True)
    settings: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Agent(IdMixin, TimestampMixin, Base):
    """Permanent identity. `key` never changes; names live in AgentProfile."""

    __tablename__ = "agents"

    key: Mapped[str] = mapped_column(String(40), unique=True)
    role: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    is_enabled: Mapped[bool] = mapped_column(default=True)


class AgentProfile(IdMixin, TimestampMixin, Base):
    """How one owner sees an agent. Changing it never changes identity or permissions."""

    __tablename__ = "agent_profiles"
    __table_args__ = (UniqueConstraint("agent_id", "owner_id"),)

    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    display_name: Mapped[str] = mapped_column(String(80))
    avatar: Mapped[str | None] = mapped_column(String(400))
    personality: Mapped[str | None] = mapped_column(Text)
    communication_preferences: Mapped[dict[str, Any]] = mapped_column(default=dict)


class AgentPermission(IdMixin, TimestampMixin, Base):
    __tablename__ = "agent_permissions"
    __table_args__ = (UniqueConstraint("agent_id", "tool"),)

    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    tool: Mapped[str] = mapped_column(String(60))
    allowed: Mapped[bool] = mapped_column(default=True)
    write_paths: Mapped[list[Any]] = mapped_column(default=list)
