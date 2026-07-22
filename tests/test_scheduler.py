from datetime import datetime, timedelta

import pytest

from clockcli.clock import FakeClock
from clockcli.models import Alarm, Recurrence, Timer
from clockcli.repository import Repository
from clockcli.scheduler import Scheduler


class FakeRinger:
    """Records ring requests instead of making sound."""

    def __init__(self):
        self.calls = []
        self._ringing = False
        self.info = None

    def start(self, kind, ref_id, title, body):
        self.calls.append((kind, ref_id, title, body))
        self.info = (kind, ref_id, title, body)
        self._ringing = True

    def stop(self):
        self._ringing = False

    def is_ringing(self):
        return self._ringing

    def current(self):
        return self.info


@pytest.fixture
def env(tmp_path):
    repo = Repository(tmp_path / "store.json")
    ringer = FakeRinger()
    clock = FakeClock(datetime(2026, 7, 22, 6, 0, 0))
    sched = Scheduler(repo, ringer, clock)
    return repo, ringer, sched


def daily(hour, minute, **kw):
    return Alarm(id=0, hour=hour, minute=minute,
                 recurrence=Recurrence.daily(), **kw)


def test_fires_at_its_time(env):
    repo, ringer, sched = env
    repo.add_alarm(daily(7, 0, label="wake"))

    sched._last_tick = datetime(2026, 7, 22, 6, 59, 0)
    fired, soonest = sched.tick(datetime(2026, 7, 22, 6, 59, 30))
    assert fired is False
    assert soonest == datetime(2026, 7, 22, 7, 0, 0)

    fired, _ = sched.tick(datetime(2026, 7, 22, 7, 0, 0))
    assert fired is True
    assert ringer.calls == [("alarm", 1, "wake", "It's 07:00")]


def test_recurring_reschedules_next_day(env):
    repo, ringer, sched = env
    repo.add_alarm(daily(7, 0))

    sched._last_tick = datetime(2026, 7, 22, 6, 59)
    sched.tick(datetime(2026, 7, 22, 7, 0, 0))       # fires today
    # Immediately re-ticking the same instant must NOT re-fire.
    fired, soonest = sched.tick(datetime(2026, 7, 22, 7, 0, 0))
    assert fired is False
    assert soonest == datetime(2026, 7, 23, 7, 0, 0)

    sched.tick(datetime(2026, 7, 23, 7, 0, 0))       # fires next day
    assert len(ringer.calls) == 2
    assert len(repo.alarms()) == 1                    # still present


def test_oneshot_removed_after_firing(env):
    repo, ringer, sched = env
    repo.add_alarm(Alarm(id=0, hour=8, minute=0,
                         recurrence=Recurrence.once("2026-07-22")))

    sched._last_tick = datetime(2026, 7, 22, 7, 59)
    fired, _ = sched.tick(datetime(2026, 7, 22, 8, 0, 0))
    assert fired is True
    assert repo.alarms() == []                        # consumed


def test_timer_fires_and_is_removed(env):
    repo, ringer, sched = env
    repo.add_timer(Timer(id=0, fires_at="2026-07-22T10:10:00",
                         duration_seconds=600, label="tea"))

    sched._last_tick = datetime(2026, 7, 22, 10, 9)
    fired, _ = sched.tick(datetime(2026, 7, 22, 10, 10, 0))
    assert fired is True
    assert ringer.calls[0][0] == "timer"
    assert repo.timers() == []


def test_missed_alarm_fires_on_resume(env):
    # last_tick is well before the alarm; a big jump (suspend) still fires it.
    repo, ringer, sched = env
    repo.add_alarm(daily(7, 0, label="wake"))

    sched._last_tick = datetime(2026, 7, 22, 6, 0)
    fired, _ = sched.tick(datetime(2026, 7, 22, 9, 0))  # woke up at 09:00
    assert fired is True
    assert ringer.calls[0][1] == 1


def test_snooze_reschedules(env):
    repo, ringer, sched = env
    sched._last_tick = datetime(2026, 7, 22, 10, 0)
    sched.add_snooze(datetime(2026, 7, 22, 10, 5), "alarm", 1, "wake", "It's 07:00")

    fired, soonest = sched.tick(datetime(2026, 7, 22, 10, 4))
    assert fired is False
    assert soonest == datetime(2026, 7, 22, 10, 5)

    fired, _ = sched.tick(datetime(2026, 7, 22, 10, 5))
    assert fired is True
    assert ringer.calls[0][0] == "snooze"
    assert sched.snoozes() == []                       # consumed


def test_disabled_alarm_never_fires(env):
    repo, ringer, sched = env
    repo.add_alarm(daily(7, 0, enabled=False))

    sched._last_tick = datetime(2026, 7, 22, 6, 59)
    fired, soonest = sched.tick(datetime(2026, 7, 22, 7, 0, 0))
    assert fired is False
    assert soonest is None
    assert ringer.calls == []


def test_next_event_reports_soonest(env):
    repo, ringer, sched = env
    repo.add_alarm(daily(7, 0, label="early"))
    repo.add_alarm(daily(9, 0, label="late"))
    nxt = sched.next_event(datetime(2026, 7, 22, 6, 0))
    assert nxt.title == "early"
    assert nxt.fire_at == datetime(2026, 7, 22, 7, 0)
