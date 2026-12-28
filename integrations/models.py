"""Database models for Phases 2 and 3.

They use their own metadata and their own migration branch (`extensions`), so the
Phase 1 database does not contain them until that branch is applied.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import MetaData, String, Text, UniqueConstraint
from sqlalchemy import Uuid as UUIDType
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from database.models.base import NAMING, Base, IdMixin, TimestampMixin


class ExtensionBase(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = Base.type_annotation_map


# References to Phase 1 tables are plain UUID columns here; the extension migration
# adds the foreign keys.


class Meeting(IdMixin, TimestampMixin, ExtensionBase):
    __tablename__ = "meetings"
    owner_id: Mapped[uuid.UUID] = mapped_column(UUIDType, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDType, index=True)
    title: Mapped[str] = mapped_column(String(240))
    reason: Mapped[str] = mapped_column(String(60))
    # proposed -> confirmed only once the calendar provider has acknowledged the event
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    starts_at: Mapped[datetime | None]
    ends_at: Mapped[datetime | None]
    summary: Mapped[str | None] = mapped_column(Text)


class MeetingParticipant(IdMixin, TimestampMixin, ExtensionBase):
    __tablename__ = "meeting_participants"
    __table_args__ = (UniqueConstraint("meeting_id", "participant_kind", "participant_id"),)
    meeting_id: Mapped[uuid.UUID] = mapped_column(UUIDType, index=True)
    participant_kind: Mapped[str] = mapped_column(String(10))  # user | agent
    participant_id: Mapped[uuid.UUID] = mapped_column(UUIDType)
    speaking_order: Mapped[int | None]
    consented_at: Mapped[datetime | None]


class MeetingAgendaItem(IdMixin, TimestampMixin, ExtensionBase):
    __tablename__ = "meeting_agendas"
    meeting_id: Mapped[uuid.UUID] = mapped_column(UUIDType, index=True)
    position: Mapped[int]
    title: Mapped[str] = mapped_column(String(240))
    presenter_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType)
    prepared_report: Mapped[str | None] = mapped_column(Text)


class MeetingTranscriptSegment(IdMixin, TimestampMixin, ExtensionBase):
    __tablename__ = "meeting_transcripts"
    meeting_id: Mapped[uuid.UUID] = mapped_column(UUIDType, index=True)
    position: Mapped[int]
    speaker: Mapped[str] = mapped_column(String(120))
    text: Mapped[str] = mapped_column(Text)
    spoken_at: Mapped[datetime]


class MeetingDecision(IdMixin, TimestampMixin, ExtensionBase):
    __tablename__ = "meeting_decisions"
    meeting_id: Mapped[uuid.UUID] = mapped_column(UUIDType, index=True)
    text: Mapped[str] = mapped_column(Text)
    confirmed_by_owner: Mapped[bool] = mapped_column(default=False)
    created_task_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType)


class CalendarEvent(IdMixin, TimestampMixin, ExtensionBase):
    __tablename__ = "calendar_events"
    meeting_id: Mapped[uuid.UUID] = mapped_column(UUIDType, unique=True)
    provider: Mapped[str] = mapped_column(String(30))
    external_id: Mapped[str] = mapped_column(String(240))
    conference_url: Mapped[str | None] = mapped_column(String(400))
    provider_response: Mapped[dict[str, Any]] = mapped_column(default=dict)


class VoiceSession(IdMixin, TimestampMixin, ExtensionBase):
    __tablename__ = "voice_sessions"
    owner_id: Mapped[uuid.UUID] = mapped_column(UUIDType, index=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType)
    provider: Mapped[str] = mapped_column(String(30))
    state: Mapped[dict[str, Any]] = mapped_column(default=dict)
    summary: Mapped[str | None] = mapped_column(Text)
    ended_at: Mapped[datetime | None]


class PhoneCall(IdMixin, TimestampMixin, ExtensionBase):
    __tablename__ = "phone_calls"
    owner_id: Mapped[uuid.UUID] = mapped_column(UUIDType, index=True)
    voice_session_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType)
    trigger_event: Mapped[str] = mapped_column(String(60))
    priority: Mapped[str] = mapped_column(String(16))
    attempt: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(20))
    duration_seconds: Mapped[int | None]


class CommunicationPreference(IdMixin, TimestampMixin, ExtensionBase):
    __tablename__ = "communication_preferences"
    owner_id: Mapped[uuid.UUID] = mapped_column(UUIDType, unique=True)
    timezone: Mapped[str] = mapped_column(String(60), default="UTC")
    phone_number: Mapped[str | None] = mapped_column(String(32))
    calls_consented_at: Mapped[datetime | None]
    calls_opted_out: Mapped[bool] = mapped_column(default=True)
    calling_hours: Mapped[dict[str, Any]] = mapped_column(default=dict)
    max_calls_per_day: Mapped[int] = mapped_column(default=2)
    call_events: Mapped[list[Any]] = mapped_column(default=list)
