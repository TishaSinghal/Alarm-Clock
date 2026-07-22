from datetime import datetime

import pytest

from clockcli import nlp
from clockcli.models import RecurrenceKind

# A fixed reference point for all relative parsing.
NOW = datetime(2026, 7, 22, 10, 0, 0)  # a Wednesday


@pytest.mark.parametrize(
    "text, hour, minute, second",
    [
        ("6:30", 6, 30, 0),
        ("06:30", 6, 30, 0),
        ("6:30am", 6, 30, 0),
        ("6:30 pm", 18, 30, 0),
        ("6 pm", 18, 0, 0),
        ("18:30", 18, 30, 0),
        ("7am", 7, 0, 0),
        ("at 7", 7, 0, 0),
        ("noon", 12, 0, 0),
        ("midnight", 0, 0, 0),
        ("6:30:15", 6, 30, 15),
        ("12am", 0, 0, 0),
        ("12pm", 12, 0, 0),
    ],
)
def test_absolute_times(text, hour, minute, second):
    result = nlp.parse(text, NOW)
    assert (result.hour, result.minute, result.second) == (hour, minute, second)
    assert result.recurrence.kind is RecurrenceKind.ONCE
    assert result.recurrence.date is None  # "next occurrence", not pinned


@pytest.mark.parametrize(
    "text, kind, days, hour, minute",
    [
        ("every day at 7", RecurrenceKind.DAILY, (), 7, 0),
        ("daily at 7:00", RecurrenceKind.DAILY, (), 7, 0),
        ("every weekday at 6:30", RecurrenceKind.WEEKDAYS, (), 6, 30),
        ("weekdays at 6:30", RecurrenceKind.WEEKDAYS, (), 6, 30),
        ("weekends at 9", RecurrenceKind.WEEKENDS, (), 9, 0),
        ("every mon,wed,fri at 6", RecurrenceKind.CUSTOM, (0, 2, 4), 6, 0),
        ("every mon wed fri at 6", RecurrenceKind.CUSTOM, (0, 2, 4), 6, 0),
        ("every monday at 8", RecurrenceKind.CUSTOM, (0,), 8, 0),
        ("mondays at 8am", RecurrenceKind.CUSTOM, (0,), 8, 0),
    ],
)
def test_recurring(text, kind, days, hour, minute):
    result = nlp.parse(text, NOW)
    assert result.recurrence.kind is kind
    assert result.recurrence.days == days
    assert (result.hour, result.minute) == (hour, minute)


def test_day_relative():
    tomorrow = nlp.parse("tomorrow 7am", NOW)
    assert tomorrow.recurrence.kind is RecurrenceKind.ONCE
    assert tomorrow.recurrence.date == "2026-07-23"
    assert (tomorrow.hour, tomorrow.minute) == (7, 0)

    today = nlp.parse("today 18:00", NOW)
    assert today.recurrence.date == "2026-07-22"
    assert (today.hour, today.minute) == (18, 0)


@pytest.mark.parametrize(
    "text, hour, minute, second",
    [
        ("in 20 minutes", 10, 20, 0),
        ("in 2h30m", 12, 30, 0),
        ("in 90s", 10, 1, 30),
        ("in 30 seconds", 10, 0, 30),
        ("in 1 hour", 11, 0, 0),
    ],
)
def test_relative_creates_pinned_oneshot(text, hour, minute, second):
    result = nlp.parse(text, NOW)
    assert (result.hour, result.minute, result.second) == (hour, minute, second)
    assert result.recurrence.kind is RecurrenceKind.ONCE
    assert result.recurrence.date == "2026-07-22"  # pinned to a real date


@pytest.mark.parametrize(
    "text, seconds",
    [
        ("10m", 600),
        ("1h30m", 5400),
        ("90s", 90),
        ("in 5 minutes", 300),
        ("45", 2700),          # bare number = minutes
        ("2h", 7200),
        ("1 hour 30 minutes", 5400),
    ],
)
def test_parse_duration(text, seconds):
    assert nlp.parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "gibberish", "every weekday"])
def test_parse_errors(text):
    with pytest.raises(nlp.ParseError):
        nlp.parse(text, NOW)


@pytest.mark.parametrize("text", ["banana", "soon", ""])
def test_parse_duration_errors(text):
    with pytest.raises(nlp.ParseError):
        nlp.parse_duration(text)
