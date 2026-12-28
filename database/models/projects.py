from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from database.models.base import Base, IdMixin, TimestampMixin
from database.models.enums import Priority, ProjectStatus, TaskStatus


class Project(IdMixin, TimestampMixin, Base):
    __tablename__ = "projects"

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    request: Mapped[str] = mapped_column(Text)
    workflow: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(24), default=ProjectStatus.PLANNING, index=True)
    status_before_pause: Mapped[str | None] = mapped_column(String(24))
    complexity: Mapped[str | None] = mapped_column(String(20))
    source: Mapped[dict[str, Any]] = mapped_column(default=dict)
    spec: Mapped[dict[str, Any]] = mapped_column(default=dict)
    plan: Mapped[dict[str, Any]] = mapped_column(default=dict)
    final_report: Mapped[dict[str, Any]] = mapped_column(default=dict)

    budget_usd: Mapped[float] = mapped_column(Numeric(10, 2, asdecimal=False), default=10.0)
    require_plan_approval: Mapped[bool] = mapped_column(default=True)
    max_parallel_tasks: Mapped[int] = mapped_column(default=3)
    max_attempts: Mapped[int] = mapped_column(default=3)

    # The worker advances the project graph whenever this is set.
    needs_advance: Mapped[bool] = mapped_column(default=True)
    not_before: Mapped[datetime | None]
    provider_failures: Mapped[int] = mapped_column(default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(80))
    lease_expires_at: Mapped[datetime | None]
    error: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None]


class ProjectRequirement(IdMixin, TimestampMixin, Base):
    __tablename__ = "project_requirements"
    __table_args__ = (UniqueConstraint("project_id", "key"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    key: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20))  # functional | non_functional | story
    text: Mapped[str] = mapped_column(Text)
    acceptance_criteria: Mapped[list[Any]] = mapped_column(default=list)


class ProjectMilestone(IdMixin, TimestampMixin, Base):
    __tablename__ = "project_milestones"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    position: Mapped[int]
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    reached_at: Mapped[datetime | None]


class GithubRepository(IdMixin, TimestampMixin, Base):
    __tablename__ = "github_repositories"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), unique=True)
    full_name: Mapped[str] = mapped_column(String(200))
    default_branch: Mapped[str] = mapped_column(String(120), default="main")
    pull_request_number: Mapped[int | None]
    pull_request_url: Mapped[str | None] = mapped_column(String(400))


class Task(IdMixin, TimestampMixin, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "key"),
        # Lets task_dependencies prove that both ends belong to the same project.
        UniqueConstraint("id", "project_id", name="uq_tasks_id_project"),
        CheckConstraint(
            "status <> 'completed' OR COALESCE((completion_evidence->>'passed')::boolean, false)",
            name="completed_needs_evidence",
        ),
        Index("ix_tasks_queue", "status", "paused", "lease_expires_at"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    parent_task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"))
    key: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    phase: Mapped[str] = mapped_column(String(20))
    # Which deterministic check decides completion; see orchestration/nodes/gates.py.
    gate: Mapped[str] = mapped_column(String(20))
    agent_key: Mapped[str] = mapped_column(String(40), index=True)
    priority: Mapped[str] = mapped_column(String(12), default=Priority.NORMAL)
    status: Mapped[str] = mapped_column(String(16), default=TaskStatus.PENDING)
    outcome: Mapped[str | None] = mapped_column(String(12))
    paused: Mapped[bool] = mapped_column(default=False)
    blocked_reason: Mapped[str | None] = mapped_column(Text)

    required_inputs: Mapped[list[Any]] = mapped_column(default=list)
    expected_outputs: Mapped[list[Any]] = mapped_column(default=list)
    acceptance_criteria: Mapped[list[Any]] = mapped_column(default=list)
    requirement_keys: Mapped[list[Any]] = mapped_column(default=list)
    write_paths: Mapped[list[Any]] = mapped_column(default=list)
    requires_approval: Mapped[bool] = mapped_column(default=False)
    deadline: Mapped[datetime | None]

    attempt: Mapped[int] = mapped_column(default=1)
    # Rises when the owner retries or reassigns: the task then starts a fresh graph.
    generation: Mapped[int] = mapped_column(default=1)
    provider_failures: Mapped[int] = mapped_column(default=0)
    not_before: Mapped[datetime | None]
    max_attempts: Mapped[int] = mapped_column(default=3)
    budget_usd: Mapped[float | None] = mapped_column(Numeric(10, 2, asdecimal=False))
    branch: Mapped[str | None] = mapped_column(String(160))
    base_commit: Mapped[str | None] = mapped_column(String(64))
    merged_commit: Mapped[str | None] = mapped_column(String(64))
    completion_evidence: Mapped[dict[str, Any]] = mapped_column(default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(default=dict)
    latest_report: Mapped[str | None] = mapped_column(Text)

    # Set when a paused graph can continue (an approval was decided, for example).
    resume_ready: Mapped[bool] = mapped_column(default=False)
    lease_owner: Mapped[str | None] = mapped_column(String(80))
    lease_expires_at: Mapped[datetime | None]
    active_agent: Mapped[str | None] = mapped_column(String(40))
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]


class TaskDependency(Base):
    __tablename__ = "task_dependencies"
    __table_args__ = (
        CheckConstraint("task_id <> depends_on_id", name="not_self"),
        # Composite keys: a dependency can never cross projects.
        ForeignKeyConstraint(["task_id", "project_id"], ["tasks.id", "tasks.project_id"], name="fk_dep_task"),
        ForeignKeyConstraint(
            ["depends_on_id", "project_id"], ["tasks.id", "tasks.project_id"], name="fk_dep_depends_on"
        ),
    )

    task_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    depends_on_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(index=True)


class TaskAssignment(IdMixin, TimestampMixin, Base):
    __tablename__ = "task_assignments"
    __table_args__ = (
        Index(
            "uq_task_assignments_active", "task_id", unique=True, postgresql_where=text("ended_at IS NULL")
        ),
    )

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), index=True)
    agent_key: Mapped[str] = mapped_column(String(40), index=True)
    assigned_by: Mapped[str] = mapped_column(String(80))
    attempt: Mapped[int] = mapped_column(default=1)
    outcome: Mapped[str | None] = mapped_column(String(20))
    ended_at: Mapped[datetime | None]


class AgentMessage(IdMixin, Base):
    __tablename__ = "agent_messages"

    sender_agent_id: Mapped[str] = mapped_column(String(40))
    receiver_agent_id: Mapped[str] = mapped_column(String(40))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    message_type: Mapped[str] = mapped_column(String(32))
    message_content: Mapped[dict[str, Any]] = mapped_column(default=dict)
    timestamp: Mapped[datetime] = mapped_column(index=True)
    priority: Mapped[str] = mapped_column(String(12), default=Priority.NORMAL)
    status: Mapped[str] = mapped_column(String(16), default="delivered")
