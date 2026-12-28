from datetime import datetime

import pytest

from booking.calendar import Calendar


def at(hour):
    return datetime(2026, 3, 2, hour)


def test_booking_is_listed():
    calendar = Calendar()
    calendar.book("Blue", at(9), at(10), "Ada")
    assert [b.person for b in calendar.for_room("Blue")] == ["Ada"]


def test_same_start_is_refused():
    calendar = Calendar()
    calendar.book("Blue", at(9), at(10), "Ada")
    with pytest.raises(ValueError):
        calendar.book("Blue", at(9), at(11), "Bob")
