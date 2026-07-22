import json

from clockcli.models import Alarm, Recurrence, Timer
from clockcli.repository import Repository


def make_alarm(hour=7, minute=0, label="wake"):
    return Alarm(id=0, hour=hour, minute=minute, recurrence=Recurrence.daily(),
                 label=label, created_at="2026-07-22T10:00:00")


def test_add_assigns_incrementing_ids(tmp_path):
    repo = Repository(tmp_path / "store.json")
    a = repo.add_alarm(make_alarm(label="one"))
    b = repo.add_alarm(make_alarm(label="two"))
    assert (a.id, b.id) == (1, 2)
    assert [x.label for x in repo.alarms()] == ["one", "two"]


def test_persists_and_reloads(tmp_path):
    path = tmp_path / "store.json"
    repo = Repository(path)
    repo.add_alarm(make_alarm(hour=6, minute=30, label="gym"))

    # A brand-new Repository over the same file must see the data.
    reloaded = Repository(path)
    alarms = reloaded.alarms()
    assert len(alarms) == 1
    assert alarms[0].label == "gym"
    assert alarms[0].hhmm() == "06:30"


def test_ids_do_not_reuse_after_reload(tmp_path):
    path = tmp_path / "store.json"
    repo = Repository(path)
    repo.add_alarm(make_alarm(label="one"))
    repo.remove_alarm(1)

    reloaded = Repository(path)
    fresh = reloaded.add_alarm(make_alarm(label="two"))
    assert fresh.id == 2  # counter is not derived from remaining items


def test_enable_disable_and_remove(tmp_path):
    repo = Repository(tmp_path / "store.json")
    a = repo.add_alarm(make_alarm())
    assert repo.set_alarm_enabled(a.id, False).enabled is False
    assert repo.get_alarm(a.id).enabled is False
    assert repo.remove_alarm(a.id) is True
    assert repo.remove_alarm(a.id) is False  # already gone


def test_timers_roundtrip(tmp_path):
    path = tmp_path / "store.json"
    repo = Repository(path)
    t = repo.add_timer(Timer(id=0, fires_at="2026-07-22T10:10:00",
                             duration_seconds=600, label="tea"))
    assert t.id == 1
    reloaded = Repository(path)
    assert reloaded.timers()[0].label == "tea"


def test_atomic_write_leaves_no_partial_file(tmp_path):
    path = tmp_path / "store.json"
    repo = Repository(path)
    repo.add_alarm(make_alarm())
    # The temp file used during the atomic swap must not linger.
    assert not (tmp_path / "store.json.tmp").exists()
    # The persisted file must be valid JSON (never a half-write).
    data = json.loads(path.read_text())
    assert data["version"] == 1
    assert len(data["alarms"]) == 1


def test_corrupt_store_starts_empty(tmp_path):
    path = tmp_path / "store.json"
    path.write_text("{ this is not valid json ")
    repo = Repository(path)  # must not raise
    assert repo.alarms() == []
