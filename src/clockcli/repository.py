"""Persistence for alarms and timers.

A single JSON document holds everything, written atomically (write a temp file,
``fsync``, then :func:`os.replace`) so a crash mid-write can never corrupt the
store — the reader always sees either the old file or the new one, never a
half-written mix.  IDs are small monotonically-increasing integers for CLI
ergonomics (``clock rm 3``).
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .models import Alarm, Timer

_SCHEMA_VERSION = 1


class Repository:
    """In-memory model backed by an atomic JSON file.

    All mutating operations persist immediately, so the on-disk file is always
    consistent with daemon state (important: an alarm added just before a power
    loss must survive).
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._alarms: dict[int, Alarm] = {}
        self._timers: dict[int, Timer] = {}
        self._next_alarm_id = 1
        self._next_timer_id = 1
        self.load()

    # ---------------------------------------------------------------- load/save
    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                return
            try:
                data = json.loads(self.path.read_text())
            except (json.JSONDecodeError, OSError):
                # Corrupt/unreadable store: start empty rather than crash.  The
                # atomic writer means this should not happen in practice.
                return
            self._alarms = {
                a.id: a for a in (Alarm.from_dict(d) for d in data.get("alarms", []))
            }
            self._timers = {
                t.id: t for t in (Timer.from_dict(d) for d in data.get("timers", []))
            }
            self._next_alarm_id = data.get(
                "next_alarm_id", self._derive_next_id(self._alarms)
            )
            self._next_timer_id = data.get(
                "next_timer_id", self._derive_next_id(self._timers)
            )

    @staticmethod
    def _derive_next_id(items: dict[int, object]) -> int:
        return (max(items) + 1) if items else 1

    def _persist(self) -> None:
        payload = {
            "version": _SCHEMA_VERSION,
            "next_alarm_id": self._next_alarm_id,
            "next_timer_id": self._next_timer_id,
            "alarms": [a.to_dict() for a in self._alarms.values()],
            "timers": [t.to_dict() for t in self._timers.values()],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        with tmp.open("w") as fh:
            json.dump(payload, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)  # atomic on POSIX

    # ------------------------------------------------------------------- alarms
    def alarms(self) -> list[Alarm]:
        with self._lock:
            return sorted(
                self._alarms.values(), key=lambda a: (a.hour, a.minute, a.id)
            )

    def get_alarm(self, alarm_id: int) -> Alarm | None:
        with self._lock:
            return self._alarms.get(alarm_id)

    def add_alarm(self, alarm: Alarm) -> Alarm:
        with self._lock:
            alarm.id = self._next_alarm_id
            self._next_alarm_id += 1
            self._alarms[alarm.id] = alarm
            self._persist()
            return alarm

    def update_alarm(self, alarm: Alarm) -> None:
        with self._lock:
            self._alarms[alarm.id] = alarm
            self._persist()

    def remove_alarm(self, alarm_id: int) -> bool:
        with self._lock:
            existed = self._alarms.pop(alarm_id, None) is not None
            if existed:
                self._persist()
            return existed

    def set_alarm_enabled(self, alarm_id: int, enabled: bool) -> Alarm | None:
        with self._lock:
            alarm = self._alarms.get(alarm_id)
            if alarm is None:
                return None
            alarm.enabled = enabled
            self._persist()
            return alarm

    # ------------------------------------------------------------------- timers
    def timers(self) -> list[Timer]:
        with self._lock:
            return sorted(self._timers.values(), key=lambda t: (t.fires_at, t.id))

    def get_timer(self, timer_id: int) -> Timer | None:
        with self._lock:
            return self._timers.get(timer_id)

    def add_timer(self, timer: Timer) -> Timer:
        with self._lock:
            timer.id = self._next_timer_id
            self._next_timer_id += 1
            self._timers[timer.id] = timer
            self._persist()
            return timer

    def remove_timer(self, timer_id: int) -> bool:
        with self._lock:
            existed = self._timers.pop(timer_id, None) is not None
            if existed:
                self._persist()
            return existed
