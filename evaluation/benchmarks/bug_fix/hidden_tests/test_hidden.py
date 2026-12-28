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


@pytest.mark.parametrize(("start", "end"), [(9, 11), (9, 13), (10, 12), (11, 13), (10, 11)])
def test_overlap_is_refused(calendar, start, end):
    with pytest.raises(ValueError):
        calendar.book("Blue", at(start), at(end), "Bob")
    assert len(calendar.for_room("Blue")) == 1


@pytest.mark.parametrize(("room", "start", "end"), [("Blue", 8, 10), ("Blue", 12, 13), ("Red", 10, 12)])
def test_free_times_stay_possible(calendar, room, start, end):
    assert calendar.book(room, at(start), at(end), "Bob").person == "Bob"
