"""Evidence, control and memory tables."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Identity, Index, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from database.models.base import Base, CreatedMixin, IdMixin, TimestampMixin
from database.models.enums import ApprovalStatus


class AgentExecutionLog(CreatedMixin, Base):
    """One row per step of an agent run. The rows of a run, in order, are its transcript."""

    __tablename__ = "agent_execution_logs"
    __table_args__ = (UniqueConstraint("run_id", "seq"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    agent_key: Mapped[str] = mapped_column(String(40), index=True)
    run_id: Mapped[str] = mapped_column(String(120))
    seq: Mapped[int]
    kind: Mapped[str] = mapped_column(String(20))  # user | model | tool_results
    message: Mapped[dict[str, Any]] = mapped_column(default=dict)
    provider: Mapped[str | None] = mapped_column(String(20))
    model: Mapped[str | None] = mapped_column(String(80))
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cache_read_tokens: Mapped[int] = mapped_column(default=0)
    cache_write_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[float] = mapped_column(Numeric(12, 6, asdecimal=False), default=0)
    duration_ms: Mapped[int] = mapped_column(default=0)


class ToolExecutionRecord(CreatedMixin, Base):
    __tablename__ = "tool_execution_records"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    agent_key: Mapped[str] = mapped_column(String(40))
    tool: Mapped[str] = mapped_column(String(60), index=True)
    arguments: Mapped[dict[str, Any]] = mapped_column(default=dict)
    decision: Mapped[str] = mapped_column(String(12))  # allowed | denied
    ok: Mapped[bool]
    result: Mapped[dict[str, Any]] = mapped_column(default=dict)
    duration_ms: Mapped[int] = mapped_column(default=0)


class CodeReviewReport(IdMixin, CreatedMixin, Base):
    __tablename__ = "code_review_reports"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), index=True)
    attempt: Mapped[int]
    reviewer: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(12), default="code")  # code | security
    decision: Mapped[str] = mapped_column(String(12))  # approved | rejected
    summary: Mapped[str] = mapped_column(Text)
    findings: Mapped[list[Any]] = mapped_column(default=list)


class TestReport(IdMixin, CreatedMixin, Base):
    __test__ = False
    __tablename__ = "test_reports"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    attempt: Mapped[int] = mapped_column(default=1)
    suite: Mapped[str] = mapped_column(String(40))
    trigger: Mapped[str] = mapped_column(String(40))  # agent | evidence_gate | testing_gate | validation
    state: Mapped[str] = mapped_column(String(16))
    total: Mapped[int] = mapped_column(default=0)
    passed: Mapped[int] = mapped_column(default=0)
    failed: Mapped[int] = mapped_column(default=0)
    skipped: Mapped[int] = mapped_column(default=0)
    coverage_percent: Mapped[float | None]
    cases: Mapped[list[Any]] = mapped_column(default=list)
    output_tail: Mapped[str] = mapped_column(Text, default="")
    commit: Mapped[str | None] = mapped_column(String(64))
    duration_ms: Mapped[int] = mapped_column(default=0)


class ApprovalRequest(IdMixin, TimestampMixin, Base):
    __tablename__ = "approval_requests"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    requested_by: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(240))
    explanation: Mapped[str] = mapped_column(Text)
    action: Mapped[dict[str, Any]] = mapped_column(default=dict)
    action_hash: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(20), default=ApprovalStatus.PENDING, index=True)


class ApprovalDecision(IdMixin, CreatedMixin, Base):
    """Append-only: who decided what, when, why, and exactly which action."""

    __tablename__ = "approval_decisions"

    request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("approval_requests.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    decision: Mapped[str] = mapped_column(String(20))
    comment: Mapped[str] = mapped_column(Text, default="")
    action_hash: Mapped[str] = mapped_column(String(64))


class AuditLog(CreatedMixin, Base):
    """Append-only record of every important operation. It is also the live event stream."""

    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_stream", "xid", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # Transaction id: lets readers skip rows whose neighbours are not committed yet.
    xid: Mapped[int] = mapped_column(BigInteger, server_default=text("(pg_current_xact_id()::text)::bigint"))
    owner_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    task_id: Mapped[uuid.UUID | None]
    actor: Mapped[str] = mapped_column(String(80))
    event: Mapped[str] = mapped_column(String(60), index=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Notification(IdMixin, CreatedMixin, Base):
    __tablename__ = "notifications"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"))
    event: Mapped[str] = mapped_column(String(60))
    level: Mapped[str] = mapped_column(String(16), default="normal")
    title: Mapped[str] = mapped_column(String(240))
    body: Mapped[str] = mapped_column(Text, default="")
    channel: Mapped[str] = mapped_column(String(20), default="in_app")
    read_at: Mapped[datetime | None]


class ProjectMemory(IdMixin, TimestampMixin, Base):
    __tablename__ = "project_memory"
    __table_args__ = (UniqueConstraint("project_id", "kind", "key"),)

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # requirement | decision | convention | code | bug | ...
    key: Mapped[str] = mapped_column(String(300))
    content: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(300), default="")


class AgentMemory(IdMixin, TimestampMixin, Base):
    __tablename__ = "agent_memory"

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    agent_key: Mapped[str] = mapped_column(String(40), index=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"))
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"))
    kind: Mapped[str] = mapped_column(String(20))  # lesson | performance
    content: Mapped[str] = mapped_column(Text)
