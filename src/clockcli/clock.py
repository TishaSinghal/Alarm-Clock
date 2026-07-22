"""An injectable time source.

Every module that needs "the current time" depends on a :class:`Clock` rather
than calling :func:`datetime.now` directly.  Production code uses
:class:`SystemClock`; tests use :class:`FakeClock` to make scheduling and
natural-language parsing fully deterministic (no real sleeping, no wall-clock
flakiness).
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    """The minimal time interface the engine depends on."""

    def now(self) -> datetime:
        """Return the current local time (naive ``datetime``)."""

    def sleep(self, seconds: float) -> None:
        """Block for ``seconds`` (interruptible implementations may override)."""


class SystemClock:
    """The real clock, backed by the operating system."""

    def now(self) -> datetime:
        return datetime.now()

    def sleep(self, seconds: float) -> None:  # pragma: no cover - thin wrapper
        import time

        time.sleep(seconds)


class FakeClock:
    """A controllable clock for tests.

    Time only advances when the test calls :meth:`advance` (or :meth:`set`).
    :meth:`sleep` advances the fake time instead of blocking, so schedulers can
    be driven forward instantly and deterministically.
    """

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 1, 1, 0, 0, 0)
        self._lock = threading.Lock()

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._now = self._now + timedelta(seconds=seconds)

    def set(self, when: datetime) -> None:
        with self._lock:
            self._now = when
