"""Compute the next time an alarm should fire.

Kept separate from :mod:`clockcli.models` so the data classes stay inert.  The
core primitive is :func:`next_occurrence`, which answers "given this alarm and
'now', when does it next go off?" — returning ``None`` for a one-shot whose
moment has already passed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from .models import Alarm, Recurrence, RecurrenceKind

# How far ahead to search.  Any non-empty weekday set matches within 7 days;
# 14 gives comfortable headroom without risking an unbounded loop.
_SEARCH_HORIZON_DAYS = 14


def next_occurrence(alarm: Alarm, after: datetime) -> Optional[datetime]:
    """Return the first datetime strictly after ``after`` that ``alarm`` fires.

    ``None`` means the alarm has no future occurrence (a one-shot in the past).
    """
    rec = alarm.recurrence

    if rec.kind is RecurrenceKind.ONCE:
        return _next_once(alarm, after)

    weekdays = set(rec.active_weekdays())
    if not weekdays:  # a malformed custom recurrence with no days
        return None

    for offset in range(0, _SEARCH_HORIZON_DAYS + 1):
        day = (after + timedelta(days=offset)).date()
        if day.weekday() not in weekdays:
            continue
        candidate = _at(day, alarm)
        if candidate > after:
            return candidate
    return None  # unreachable for a valid recurring alarm


def _next_once(alarm: Alarm, after: datetime) -> Optional[datetime]:
    rec = alarm.recurrence
    if rec.date:
        d = datetime.fromisoformat(rec.date).date()
        candidate = _at(d, alarm)
        return candidate if candidate > after else None

    # No pinned date: fire the next time this time-of-day occurs (today if
    # still ahead, otherwise tomorrow).
    today = _at(after.date(), alarm)
    if today > after:
        return today
    return today + timedelta(days=1)


def _at(day, alarm: Alarm) -> datetime:
    return datetime(day.year, day.month, day.day, alarm.hour, alarm.minute, alarm.second)


def next_fire(alarm: Alarm, after: datetime) -> Optional[datetime]:
    """Like :func:`next_occurrence` but returns ``None`` for disabled alarms."""
    if not alarm.enabled:
        return None
    return next_occurrence(alarm, after)
