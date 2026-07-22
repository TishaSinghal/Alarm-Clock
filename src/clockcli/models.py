"""Domain model: :class:`Alarm`, :class:`Timer`, and :class:`Recurrence`.

These are plain, serializable dataclasses with no behavior beyond describing
themselves and converting to/from JSON.  Scheduling logic (computing the next
fire time) lives in :mod:`clockcli.recurrence` so the data stays inert and easy
to reason about.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional

# Python's datetime.weekday(): Monday == 0 ... Sunday == 6.
WEEKDAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKEND = (5, 6)
WORKWEEK = (0, 1, 2, 3, 4)


class RecurrenceKind(str, Enum):
    ONCE = "once"          # a single calendar date (or the next matching day)
    DAILY = "daily"        # every day
    WEEKDAYS = "weekdays"  # Mon-Fri
    WEEKENDS = "weekends"  # Sat-Sun
    CUSTOM = "custom"      # an explicit set of weekdays


@dataclass(frozen=True)
class Recurrence:
    """When an alarm repeats.

    ``days`` is only meaningful for :attr:`RecurrenceKind.CUSTOM` and holds a
    sorted tuple of weekday integers.  ``date`` is only meaningful for
    :attr:`RecurrenceKind.ONCE`; when set it pins the alarm to that exact
    calendar date, otherwise a one-shot fires on the next day the time occurs.
    """

    kind: RecurrenceKind = RecurrenceKind.ONCE
    days: tuple[int, ...] = ()
    date: Optional[str] = None  # ISO "YYYY-MM-DD"

    @staticmethod
    def once(date: Optional[str] = None) -> "Recurrence":
        return Recurrence(RecurrenceKind.ONCE, date=date)

    @staticmethod
    def daily() -> "Recurrence":
        return Recurrence(RecurrenceKind.DAILY)

    @staticmethod
    def weekdays() -> "Recurrence":
        return Recurrence(RecurrenceKind.WEEKDAYS)

    @staticmethod
    def weekends() -> "Recurrence":
        return Recurrence(RecurrenceKind.WEEKENDS)

    @staticmethod
    def custom(days: tuple[int, ...]) -> "Recurrence":
        return Recurrence(RecurrenceKind.CUSTOM, days=tuple(sorted(set(days))))

    def active_weekdays(self) -> tuple[int, ...]:
        """The weekday set this recurrence fires on (empty for pure one-shot)."""
        if self.kind is RecurrenceKind.DAILY:
            return tuple(range(7))
        if self.kind is RecurrenceKind.WEEKDAYS:
            return WORKWEEK
        if self.kind is RecurrenceKind.WEEKENDS:
            return WEEKEND
        if self.kind is RecurrenceKind.CUSTOM:
            return self.days
        return ()

    def describe(self) -> str:
        """Human-friendly summary for the ``list`` table."""
        if self.kind is RecurrenceKind.ONCE:
            return self.date or "once"
        if self.kind is RecurrenceKind.DAILY:
            return "every day"
        if self.kind is RecurrenceKind.WEEKDAYS:
            return "weekdays"
        if self.kind is RecurrenceKind.WEEKENDS:
            return "weekends"
        return ",".join(WEEKDAY_NAMES[d] for d in self.days)

    def to_dict(self) -> dict:
        return {"kind": self.kind.value, "days": list(self.days), "date": self.date}

    @staticmethod
    def from_dict(data: dict) -> "Recurrence":
        return Recurrence(
            kind=RecurrenceKind(data.get("kind", "once")),
            days=tuple(data.get("days", ()) or ()),
            date=data.get("date"),
        )


@dataclass
class Alarm:
    id: int
    hour: int
    minute: int
    second: int = 0  # non-zero only for precise one-shot alarms ("in 30 seconds")
    recurrence: Recurrence = field(default_factory=Recurrence.once)
    label: str = ""
    enabled: bool = True
    snooze_seconds: Optional[int] = None  # per-alarm override of the default
    created_at: str = ""

    def hhmm(self) -> str:
        if self.second:
            return f"{self.hour:02d}:{self.minute:02d}:{self.second:02d}"
        return f"{self.hour:02d}:{self.minute:02d}"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "hour": self.hour,
            "minute": self.minute,
            "second": self.second,
            "recurrence": self.recurrence.to_dict(),
            "label": self.label,
            "enabled": self.enabled,
            "snooze_seconds": self.snooze_seconds,
            "created_at": self.created_at,
        }

    @staticmethod
    def from_dict(data: dict) -> "Alarm":
        return Alarm(
            id=int(data["id"]),
            hour=int(data["hour"]),
            minute=int(data["minute"]),
            second=int(data.get("second", 0)),
            recurrence=Recurrence.from_dict(data.get("recurrence", {})),
            label=data.get("label", ""),
            enabled=bool(data.get("enabled", True)),
            snooze_seconds=data.get("snooze_seconds"),
            created_at=data.get("created_at", ""),
        )


@dataclass
class Timer:
    """A one-shot countdown that fires at an absolute :attr:`fires_at`."""

    id: int
    fires_at: str        # ISO datetime
    duration_seconds: int
    label: str = ""
    created_at: str = ""

    def fires_at_dt(self) -> datetime:
        return datetime.fromisoformat(self.fires_at)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "fires_at": self.fires_at,
            "duration_seconds": self.duration_seconds,
            "label": self.label,
            "created_at": self.created_at,
        }

    @staticmethod
    def from_dict(data: dict) -> "Timer":
        return Timer(
            id=int(data["id"]),
            fires_at=data["fires_at"],
            duration_seconds=int(data.get("duration_seconds", 0)),
            label=data.get("label", ""),
            created_at=data.get("created_at", ""),
        )
