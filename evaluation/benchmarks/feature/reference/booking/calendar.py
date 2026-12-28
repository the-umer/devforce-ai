"""Meeting room bookings, kept in memory."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Booking:
    room: str
    start: datetime
    end: datetime
    person: str


class Calendar:
    def __init__(self) -> None:
        self._bookings: list[Booking] = []

    def book(self, room: str, start: datetime, end: datetime, person: str) -> Booking:
        if end <= start:
            raise ValueError("the end must be after the start")
        for other in self._bookings:
            if other.room == room and start < other.end and other.start < end:
                raise ValueError("the room is taken")
        booking = Booking(room, start, end, person)
        self._bookings.append(booking)
        return booking

    def for_room(self, room: str) -> list[Booking]:
        return sorted((b for b in self._bookings if b.room == room), key=lambda b: b.start)

    def cancel(self, booking: Booking, person: str) -> None:
        if booking not in self._bookings:
            raise LookupError("there is no such booking")
        if booking.person != person:
            raise PermissionError("only the person who booked may cancel")
        self._bookings.remove(booking)
