"""What later phases plug into. Phase 1 contains no implementation of these, and does not import this file.

Phase 2 adds meetings (calendar, meeting, email), Phase 3 adds calls (speech, telephone).
An adapter reports only what its provider confirmed. In particular, no agent may say that a
meeting exists before `CalendarProvider.create_event` has returned the provider's event ID.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol


class IntegrationError(RuntimeError):
    """The provider refused or could not be reached. Nothing may be assumed to have happened."""


# --- Phase 2: meetings ----------------------------------------------------------------


@dataclass(frozen=True)
class TimeSlot:
    starts_at: datetime  # always with a time zone
    ends_at: datetime


@dataclass(frozen=True)
class EventRequest:
    title: str
    slot: TimeSlot
    attendees: list[str]
    description: str = ""
    with_conference: bool = True
    # The same key never creates a second event, so a retry after a timeout is safe.
    idempotency_key: str = ""


@dataclass(frozen=True)
class ConfirmedEvent:
    external_id: str
    slot: TimeSlot
    conference_url: str | None
    provider_response: dict[str, object] = field(default_factory=dict)


class CalendarProvider(Protocol):
    """First adapter: Google Calendar, with an OAuth grant that the owner can withdraw."""

    async def free_slots(self, within: TimeSlot, minutes: int) -> list[TimeSlot]: ...

    async def create_event(self, request: EventRequest) -> ConfirmedEvent: ...

    async def cancel_event(self, external_id: str) -> None: ...


@dataclass(frozen=True)
class TranscriptSegment:
    speaker: str
    text: str
    spoken_at: datetime


class MeetingProvider(Protocol):
    """Joins a meeting as one clearly named participant that speaks for the agents."""

    async def join(self, conference_url: str, display_name: str) -> str: ...

    async def say(self, session_id: str, audio: AsyncIterator[bytes]) -> None: ...

    def listen(self, session_id: str) -> AsyncIterator[TranscriptSegment]: ...

    async def leave(self, session_id: str) -> None: ...


class EmailProvider(Protocol):
    async def send(self, to: list[str], subject: str, text: str, idempotency_key: str) -> str: ...


# --- Phase 3: calls -------------------------------------------------------------------


class SpeechToText(Protocol):
    def transcribe(self, audio: AsyncIterator[bytes]) -> AsyncIterator[str]: ...


class TextToSpeech(Protocol):
    def speak(self, text: str, voice: str) -> AsyncIterator[bytes]: ...


@dataclass(frozen=True)
class CallStatus:
    external_id: str
    state: Literal["ringing", "answered", "no_answer", "busy", "failed", "ended"]
    seconds: int = 0


class TelephoneProvider(Protocol):
    """Used only after the owner has given consent, inside their calling hours and below their daily limit."""

    async def call(self, number: str, stream_url: str, idempotency_key: str) -> CallStatus: ...

    async def hang_up(self, external_id: str) -> CallStatus: ...
