"""Natural-language scheduling.

Turns phrases like ``"every weekday at 6:30"``, ``"tomorrow 7am"`` or
``"in 20 minutes"`` into a structured :class:`ParsedAlarm`, and duration
phrases like ``"1h30m"`` into a number of seconds for timers.

This is a small, deliberately hand-written grammar rather than a dependency on
``dateparser`` — it keeps behavior predictable, dependency-free, and fully unit
tested.  The strategy is layered: peel off a relative duration, then a
recurrence, then a day word (today/tomorrow), then a time-of-day, validating
what remains.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .models import Recurrence, WEEKEND, WORKWEEK


class ParseError(ValueError):
    """Raised when a phrase cannot be understood as a time/recurrence."""


@dataclass
class ParsedAlarm:
    hour: int
    minute: int
    second: int
    recurrence: Recurrence


# --------------------------------------------------------------------------- #
# Vocabulary
# --------------------------------------------------------------------------- #
_DAY_ALIASES = {
    "monday": 0, "mon": 0, "mondays": 0,
    "tuesday": 1, "tue": 1, "tues": 1, "tuesdays": 1,
    "wednesday": 2, "wed": 2, "weds": 2, "wednesdays": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "thursdays": 3,
    "friday": 4, "fri": 4, "fridays": 4,
    "saturday": 5, "sat": 5, "saturdays": 5,
    "sunday": 6, "sun": 6, "sundays": 6,
}
_DAILY_WORDS = {"daily", "everyday"}
_WEEKDAY_WORDS = {"weekday", "weekdays"}
_WEEKEND_WORDS = {"weekend", "weekends"}
_MARKER_WORDS = {"every", "each", "on", "at"}

_DURATION_UNITS = {
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
}
# The trailing look-ahead forbids a following letter (so "h" doesn't swallow
# the start of "hello") while still allowing a digit — the key to compact forms
# like "1h30m", where "h" is immediately followed by "3".
_DURATION_RE = re.compile(
    r"(\d+)\s*(hours|hour|hrs|hr|minutes|minute|mins|min|seconds|second|secs|sec|h|m|s)(?![a-z])"
)
# A time such as 6, 6:30, 6:30:15, optionally suffixed with am/pm.
_TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?")


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def parse(text: str, now: datetime) -> ParsedAlarm:
    """Parse ``text`` into a :class:`ParsedAlarm`, relative to ``now``.

    Raises :class:`ParseError` with a human-readable message on failure.
    """
    s = _normalize(text)
    if not s:
        raise ParseError("empty time expression")

    # 1. A pure relative duration ("in 20 minutes", "90s") → precise one-shot.
    seconds = _match_relative(s)
    if seconds is not None:
        target = now + timedelta(seconds=seconds)
        return ParsedAlarm(
            target.hour, target.minute, target.second,
            Recurrence.once(target.date().isoformat()),
        )

    # 2. Recurrence keywords ("every weekday", "daily", "mon,wed").
    recurrence, remainder = _extract_recurrence(s)

    # 3. Day word ("today"/"tomorrow") for one-shots.
    day_offset, remainder = _extract_day_word(remainder)

    # 4. The time of day is mandatory.
    tod = _extract_time(remainder)
    if tod is None:
        raise ParseError(f"could not find a time in {text!r}")
    hour, minute, second = tod

    if recurrence is None:
        if day_offset is not None:
            date = (now + timedelta(days=day_offset)).date()
            recurrence = Recurrence.once(date.isoformat())
        else:
            recurrence = Recurrence.once()  # next time this HH:MM comes around

    return ParsedAlarm(hour, minute, second, recurrence)


def parse_duration(text: str) -> int:
    """Parse a timer duration into seconds.

    Accepts ``"10m"``, ``"1h30m"``, ``"90s"``, ``"in 5 minutes"`` and a bare
    number (interpreted as minutes, the common timer convention).
    """
    s = _normalize(text)
    s = re.sub(r"^(in|for)\s+", "", s)
    total = _sum_durations(s)
    if total is not None and total > 0:
        return total
    if s.isdigit():  # "clock timer 10" -> 10 minutes
        return int(s) * 60
    raise ParseError(f"could not understand duration {text!r}")


# --------------------------------------------------------------------------- #
# Duration helpers
# --------------------------------------------------------------------------- #
def _sum_durations(s: str) -> int | None:
    matches = _DURATION_RE.findall(s)
    if not matches:
        return None
    # Reject stray text so "6:30 dinner" isn't silently read as a duration.
    stripped = _DURATION_RE.sub("", s)
    if re.search(r"[a-z0-9]", stripped.replace("and", "")):
        return None
    return sum(int(qty) * _DURATION_UNITS[unit] for qty, unit in matches)


def _match_relative(s: str) -> int | None:
    """Return seconds if ``s`` is a relative offset, else ``None``."""
    if s.startswith("in "):
        return _sum_durations(s[3:].strip())
    return _sum_durations(s)  # bare "20m", "1h30m"


# --------------------------------------------------------------------------- #
# Recurrence / day extraction
# --------------------------------------------------------------------------- #
def _extract_recurrence(s: str) -> tuple[Recurrence | None, str]:
    words = s.replace(",", " ").split()
    custom: set[int] = set()
    daily = weekdays = weekends = False
    leftover: list[str] = []

    for w in words:
        if w in _DAILY_WORDS or w == "day":
            daily = True
        elif w in _WEEKDAY_WORDS:
            weekdays = True
        elif w in _WEEKEND_WORDS:
            weekends = True
        elif w in _DAY_ALIASES:
            custom.add(_DAY_ALIASES[w])
        elif w in _MARKER_WORDS:
            leftover.append(w)  # keep "at"/"on" for the time extractor
        else:
            leftover.append(w)

    remainder = " ".join(leftover)
    if daily:
        return Recurrence.daily(), remainder
    if weekdays and weekends:
        return Recurrence.daily(), remainder
    if weekdays:
        return Recurrence.weekdays(), remainder
    if weekends:
        return Recurrence.weekends(), remainder
    if custom:
        # Normalize well-known sets so the list view reads nicely.
        if custom == set(WORKWEEK):
            return Recurrence.weekdays(), remainder
        if custom == set(WEEKEND):
            return Recurrence.weekends(), remainder
        return Recurrence.custom(tuple(sorted(custom))), remainder
    return None, remainder


def _extract_day_word(s: str) -> tuple[int | None, str]:
    words = s.split()
    offset: int | None = None
    leftover: list[str] = []
    for w in words:
        if w == "today":
            offset = 0
        elif w == "tomorrow":
            offset = 1
        else:
            leftover.append(w)
    return offset, " ".join(leftover)


# --------------------------------------------------------------------------- #
# Time-of-day extraction
# --------------------------------------------------------------------------- #
def _extract_time(s: str) -> tuple[int, int, int] | None:
    s = s.strip()
    if "noon" in s:
        return 12, 0, 0
    if "midnight" in s:
        return 0, 0, 0

    match = _TIME_RE.search(s)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    second = int(match.group(3) or 0)
    meridiem = (match.group(4) or "").replace(".", "")

    if meridiem == "pm" and hour < 12:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0

    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        return None
    return hour, minute, second
