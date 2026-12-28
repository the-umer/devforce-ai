import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from booking.calendar import Calendar  # noqa: E402


def at(hour):
    return datetime(2026, 3, 2, hour)


@pytest.fixture
def calendar():
    calendar = Calendar()
    calendar.book("Blue", at(10), at(12), "Ada")
    return calendar


def test_cancel_frees_the_room(calendar):
    (booking,) = calendar.for_room("Blue")
    calendar.cancel(booking, "Ada")
    assert calendar.for_room("Blue") == []
    calendar.book("Blue", at(10), at(12), "Bob")


def test_only_the_booker_may_cancel(calendar):
    (booking,) = calendar.for_room("Blue")
    with pytest.raises(PermissionError):
        calendar.cancel(booking, "Bob")
    assert calendar.for_room("Blue") == [booking]


def test_cancel_twice(calendar):
    (booking,) = calendar.for_room("Blue")
    calendar.cancel(booking, "Ada")
    with pytest.raises(LookupError):
        calendar.cancel(booking, "Ada")


def test_existing_behaviour_is_kept(calendar):
    with pytest.raises(ValueError):
        calendar.book("Blue", at(11), at(13), "Bob")
