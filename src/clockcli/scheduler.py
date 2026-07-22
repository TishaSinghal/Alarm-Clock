"""The timing engine that lives inside the daemon.

Responsibilities:

* Work out the soonest moment any alarm/timer/snooze should fire.
* Sleep until then — but interruptibly, so a new alarm or a dismiss takes effect
  immediately rather than after a poll interval.
* Fire due items (hand them to the :class:`~clockcli.ringer.Ringer`) and manage
  their aftermath: one-shots are removed, recurring alarms roll to their next
  occurrence, timers are deleted.
* Recover gracefully from clock jumps: because each pass recomputes from the
  wall clock relative to the last processed instant, an alarm whose time passed
  while the machine was asleep fires on wake instead of being lost.

The decision logic is isolated in :meth:`Scheduler.tick`, a synchronous,
side-effecting-but-thread-free method, so it can be unit tested with a
``FakeClock`` and a fake ringer.  The threaded loop (:meth:`run`) is a thin
wrapper around it.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from .clock import Clock
from .models import Alarm, RecurrenceKind, Timer
from .recurrence import next_fire
from .repository import Repository

# Longest we ever sleep in one go.  Caps drift and forces a periodic recompute
# so suspend/resume and external store edits are noticed promptly.
IDLE_CAP_SECONDS = 30.0


@dataclass
class Snooze:
    fire_at: datetime
    kind: str
    ref_id: int
    title: str
    body: str


@dataclass
class _Event:
    fire_at: datetime
    kind: str          # "alarm" | "timer" | "snooze"
    ref_id: int
    title: str
    body: str
    obj: object        # the originating Alarm / Timer / Snooze


class Scheduler:
    def __init__(self, repo: Repository, ringer, clock: Clock) -> None:
        self._repo = repo
        self._ringer = ringer
        self._clock = clock
        self._snoozes: list[Snooze] = []
        self._last_tick = clock.now()
        self._wake = threading.Event()
        self._running = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    # --------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self._last_tick = self._clock.now()
        self._running.set()
        self._thread = threading.Thread(target=self.run, name="scheduler",
                                        daemon=True)
        self._thread.start()

    def run(self) -> None:
        while self._running.is_set():
            now = self._clock.now()
            fired, soonest = self.tick(now)
            if fired:
                continue  # re-tick immediately to catch coincident items
            timeout = IDLE_CAP_SECONDS
            if soonest is not None:
                timeout = max(0.0, min((soonest - now).total_seconds(),
                                       IDLE_CAP_SECONDS))
            self._wake.wait(timeout)
            self._wake.clear()

    def stop(self) -> None:
        self._running.clear()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def wake(self) -> None:
        """Interrupt the current wait so the schedule is recomputed now."""
        self._wake.set()

    # ------------------------------------------------------------------- snooze
    def add_snooze(self, fire_at: datetime, kind: str, ref_id: int,
                   title: str, body: str) -> None:
        with self._lock:
            self._snoozes.append(Snooze(fire_at, kind, ref_id, title, body))
        self.wake()

    def snoozes(self) -> list[Snooze]:
        with self._lock:
            return list(self._snoozes)

    # -------------------------------------------------------------- core "tick"
    def tick(self, now: datetime) -> tuple[bool, Optional[datetime]]:
        """Process one scheduling step.

        Returns ``(fired, soonest_future)``.  When ``fired`` is true the caller
        should re-tick immediately; otherwise it should wait until
        ``soonest_future`` (or the idle cap).
        """
        due, soonest = self._collect(self._last_tick, now)
        if due:
            event = due[0]
            self._fire(event)
            # Advance only past what we fired, so coincident/overdue items on a
            # resume still get processed on subsequent ticks.
            self._last_tick = event.fire_at
            return True, soonest
        self._last_tick = now
        return False, soonest

    def _collect(self, last_tick: datetime,
                 now: datetime) -> tuple[list[_Event], Optional[datetime]]:
        events: list[_Event] = []

        for alarm in self._repo.alarms():
            when = next_fire(alarm, last_tick)
            if when is not None:
                events.append(_Event(
                    when, "alarm", alarm.id,
                    alarm.label or f"Alarm {alarm.hhmm()}",
                    f"It's {alarm.hhmm()}", alarm,
                ))

        for timer in self._repo.timers():
            when = timer.fires_at_dt()
            if when > last_tick:
                events.append(_Event(
                    when, "timer", timer.id,
                    timer.label or "Timer",
                    f"{_fmt_duration(timer.duration_seconds)} timer finished",
                    timer,
                ))

        for snooze in self.snoozes():
            if snooze.fire_at > last_tick:
                events.append(_Event(snooze.fire_at, "snooze", snooze.ref_id,
                                     snooze.title, snooze.body, snooze))

        events.sort(key=lambda e: e.fire_at)
        due = [e for e in events if e.fire_at <= now]
        future = [e.fire_at for e in events if e.fire_at > now]
        return due, (min(future) if future else None)

    def _fire(self, event: _Event) -> None:
        self._ringer.start(event.kind, event.ref_id, event.title, event.body)
        if event.kind == "alarm":
            alarm: Alarm = event.obj  # type: ignore[assignment]
            if alarm.recurrence.kind is RecurrenceKind.ONCE:
                self._repo.remove_alarm(alarm.id)
        elif event.kind == "timer":
            self._repo.remove_timer(event.ref_id)
        elif event.kind == "snooze":
            with self._lock:
                if event.obj in self._snoozes:
                    self._snoozes.remove(event.obj)  # type: ignore[arg-type]

    # ------------------------------------------------------------------- status
    def next_event(self, now: datetime) -> Optional[_Event]:
        """The soonest upcoming event (for ``clock status``)."""
        events: list[_Event] = []
        for alarm in self._repo.alarms():
            when = next_fire(alarm, now)
            if when is not None:
                events.append(_Event(when, "alarm", alarm.id,
                                     alarm.label or f"Alarm {alarm.hhmm()}",
                                     alarm.hhmm(), alarm))
        for timer in self._repo.timers():
            when = timer.fires_at_dt()
            if when > now:
                events.append(_Event(when, "timer", timer.id,
                                     timer.label or "Timer", "", timer))
        for snooze in self.snoozes():
            if snooze.fire_at > now:
                events.append(_Event(snooze.fire_at, "snooze", snooze.ref_id,
                                     snooze.title, snooze.body, snooze))
        if not events:
            return None
        return min(events, key=lambda e: e.fire_at)


def _fmt_duration(seconds: int) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    parts = []
    if h:
        parts.append(f"{h}h")
    if m:
        parts.append(f"{m}m")
    if s and not h:
        parts.append(f"{s}s")
    return "".join(parts) or "0s"
