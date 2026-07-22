from datetime import datetime

from clockcli.models import Alarm, Recurrence
from clockcli.recurrence import next_fire, next_occurrence

# Reference weekdays used below:
#   2026-07-22 Wed, 07-24 Fri, 07-25 Sat, 07-26 Sun, 07-27 Mon


def alarm(hour, minute, recurrence, *, second=0, enabled=True):
    return Alarm(id=1, hour=hour, minute=minute, second=second,
                 recurrence=recurrence, enabled=enabled)


def test_once_no_date_later_today():
    now = datetime(2026, 7, 22, 10, 0)
    a = alarm(14, 30, Recurrence.once())
    assert next_occurrence(a, now) == datetime(2026, 7, 22, 14, 30)


def test_once_no_date_rolls_to_tomorrow():
    now = datetime(2026, 7, 22, 10, 0)
    a = alarm(6, 30, Recurrence.once())
    assert next_occurrence(a, now) == datetime(2026, 7, 23, 6, 30)


def test_once_pinned_future_date():
    now = datetime(2026, 7, 22, 10, 0)
    a = alarm(9, 0, Recurrence.once("2026-08-01"))
    assert next_occurrence(a, now) == datetime(2026, 8, 1, 9, 0)


def test_once_pinned_past_date_is_none():
    now = datetime(2026, 7, 22, 10, 0)
    a = alarm(9, 0, Recurrence.once("2026-07-01"))
    assert next_occurrence(a, now) is None


def test_daily_rolls_to_tomorrow_when_passed():
    now = datetime(2026, 7, 22, 10, 0)
    a = alarm(9, 0, Recurrence.daily())
    assert next_occurrence(a, now) == datetime(2026, 7, 23, 9, 0)


def test_daily_today_when_ahead():
    now = datetime(2026, 7, 22, 10, 0)
    a = alarm(23, 0, Recurrence.daily())
    assert next_occurrence(a, now) == datetime(2026, 7, 22, 23, 0)


def test_weekdays_skips_weekend():
    now = datetime(2026, 7, 24, 10, 0)  # Friday, 08:00 already passed
    a = alarm(8, 0, Recurrence.weekdays())
    assert next_occurrence(a, now) == datetime(2026, 7, 27, 8, 0)  # Monday


def test_weekdays_today_when_ahead():
    now = datetime(2026, 7, 24, 6, 0)  # Friday morning
    a = alarm(8, 0, Recurrence.weekdays())
    assert next_occurrence(a, now) == datetime(2026, 7, 24, 8, 0)


def test_weekends_from_friday():
    now = datetime(2026, 7, 24, 10, 0)  # Friday
    a = alarm(9, 0, Recurrence.weekends())
    assert next_occurrence(a, now) == datetime(2026, 7, 25, 9, 0)  # Saturday


def test_custom_mon_wed_fri():
    now = datetime(2026, 7, 22, 10, 0)  # Wed, 06:00 passed
    a = alarm(6, 0, Recurrence.custom((0, 2, 4)))
    assert next_occurrence(a, now) == datetime(2026, 7, 24, 6, 0)  # Friday


def test_strictly_after_avoids_refiring_same_instant():
    # Recomputing right after firing must advance to the next occurrence.
    now = datetime(2026, 7, 24, 8, 0, 0)  # exactly Friday 08:00
    a = alarm(8, 0, Recurrence.weekdays())
    assert next_occurrence(a, now) == datetime(2026, 7, 27, 8, 0)  # Monday


def test_second_precision_oneshot():
    now = datetime(2026, 7, 22, 10, 0, 0)
    a = alarm(10, 0, Recurrence.once("2026-07-22"), second=30)
    assert next_occurrence(a, now) == datetime(2026, 7, 22, 10, 0, 30)


def test_next_fire_none_when_disabled():
    now = datetime(2026, 7, 22, 10, 0)
    a = alarm(23, 0, Recurrence.daily(), enabled=False)
    assert next_fire(a, now) is None
    assert next_occurrence(a, now) is not None  # occurrence ignores enabled
