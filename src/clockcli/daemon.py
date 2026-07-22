"""The long-lived background process.

This is the heart of the client-daemon design.  The daemon owns the single
source of truth (the repository), the scheduler, and the ringer, and exposes
them to the ``clock`` CLI over the IPC socket.  It is spawned detached
(``start_new_session=True``) so it keeps running — and alarms keep firing —
after the terminal that launched it closes.

Command handlers are named ``_cmd_<name>`` and dispatched by
:meth:`Daemon._dispatch`.  Each returns an ``ipc.ok(...)``/``ipc.err(...)``
envelope; any exception is turned into an error reply by the IPC layer, so a
bad request can never bring the daemon down.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

from . import audio, ipc
from .clock import Clock, SystemClock
from .config import (Config, ensure_dirs, load_config, log_path, pid_path,
                     socket_path, store_path)
from .models import Alarm, Timer
from .nlp import ParseError, parse
from .recurrence import next_fire
from .repository import Repository
from .ringer import Ringer
from .scheduler import Scheduler, _fmt_duration


class Daemon:
    def __init__(self, config: Config | None = None,
                 clock: Clock | None = None) -> None:
        self.cfg = config or load_config()
        self.clock = clock or SystemClock()
        ensure_dirs()
        self.repo = Repository(store_path())
        self.ringer = Ringer(self.cfg, self.clock)
        self.scheduler = Scheduler(self.repo, self.ringer, self.clock)
        self.server = ipc.IpcServer(socket_path(), self._dispatch)
        self._shutdown = threading.Event()

    # ------------------------------------------------------------- run / stop
    def serve_forever(self) -> None:
        pid_path().write_text(str(os.getpid()))
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, self._on_signal)
        self.scheduler.start()
        self.server.start()
        try:
            self._shutdown.wait()
        finally:
            self._cleanup()

    def _on_signal(self, *_a) -> None:
        self._shutdown.set()

    def _cleanup(self) -> None:
        self.ringer.stop()
        self.scheduler.stop()
        self.server.stop()
        try:
            pid_path().unlink()
        except FileNotFoundError:
            pass

    # ---------------------------------------------------------------- dispatch
    def _dispatch(self, req: dict) -> dict:
        handler = getattr(self, f"_cmd_{req['cmd']}", None)
        if handler is None:
            return ipc.err(f"unknown command: {req['cmd']!r}")
        return handler(req.get("args", {}))

    # -------------------------------------------------------------- commands
    def _cmd_ping(self, args: dict) -> dict:
        from . import __version__
        return ipc.ok({"pid": os.getpid(), "version": __version__,
                       "backend": audio.available_backend()})

    def _cmd_shutdown(self, args: dict) -> dict:
        # Just signal; the main thread performs the actual teardown so we don't
        # try to join the IPC thread from within itself.
        self._shutdown.set()
        return ipc.ok({"stopped": True})

    def _cmd_add_alarm(self, args: dict) -> dict:
        try:
            alarm = self._build_alarm(args)
        except ParseError as exc:
            return ipc.err(str(exc))
        saved = self.repo.add_alarm(alarm)
        self.scheduler.wake()
        return ipc.ok(self._alarm_view(saved))

    def _cmd_list_alarms(self, args: dict) -> dict:
        return ipc.ok({"alarms": [self._alarm_view(a) for a in self.repo.alarms()]})

    def _cmd_remove_alarm(self, args: dict) -> dict:
        if self.repo.remove_alarm(int(args["id"])):
            self.scheduler.wake()
            return ipc.ok({"removed": int(args["id"])})
        return ipc.err(f"no alarm with id {args['id']}")

    def _cmd_set_enabled(self, args: dict) -> dict:
        alarm = self.repo.set_alarm_enabled(int(args["id"]), bool(args["enabled"]))
        if alarm is None:
            return ipc.err(f"no alarm with id {args['id']}")
        self.scheduler.wake()
        return ipc.ok(self._alarm_view(alarm))

    def _cmd_add_timer(self, args: dict) -> dict:
        seconds = int(args["seconds"])
        if seconds <= 0:
            return ipc.err("timer duration must be positive")
        now = self.clock.now()
        timer = Timer(
            id=0,
            fires_at=(now + timedelta(seconds=seconds)).isoformat(timespec="seconds"),
            duration_seconds=seconds,
            label=args.get("label", "") or "",
            created_at=now.isoformat(timespec="seconds"),
        )
        saved = self.repo.add_timer(timer)
        self.scheduler.wake()
        return ipc.ok(self._timer_view(saved))

    def _cmd_list_timers(self, args: dict) -> dict:
        return ipc.ok({"timers": [self._timer_view(t) for t in self.repo.timers()]})

    def _cmd_remove_timer(self, args: dict) -> dict:
        if self.repo.remove_timer(int(args["id"])):
            self.scheduler.wake()
            return ipc.ok({"removed": int(args["id"])})
        return ipc.err(f"no timer with id {args['id']}")

    def _cmd_snooze(self, args: dict) -> dict:
        if not self.ringer.is_ringing():
            return ipc.err("nothing is ringing to snooze")
        info = self.ringer.current()
        seconds = args.get("seconds")
        if not seconds:
            seconds = self._alarm_snooze_default(info.ref_id if info else None)
        seconds = int(seconds)
        fire_at = self.clock.now() + timedelta(seconds=seconds)
        self.scheduler.add_snooze(fire_at, info.kind, info.ref_id,
                                  info.title, info.body)
        self.ringer.stop()
        return ipc.ok({"seconds": seconds,
                       "fire_at": fire_at.isoformat(timespec="seconds")})

    def _cmd_dismiss(self, args: dict) -> dict:
        was_ringing = self.ringer.is_ringing()
        self.ringer.stop()
        return ipc.ok({"dismissed": was_ringing})

    def _cmd_status(self, args: dict) -> dict:
        now = self.clock.now()
        ringing = None
        if self.ringer.is_ringing():
            info = self.ringer.current()
            ringing = {"kind": info.kind, "id": info.ref_id, "title": info.title,
                       "body": info.body, "since": info.started_at}
        nxt = self.scheduler.next_event(now)
        next_view = None
        if nxt is not None:
            next_view = {
                "kind": nxt.kind, "id": nxt.ref_id, "title": nxt.title,
                "fire_at": nxt.fire_at.isoformat(timespec="seconds"),
                "in_seconds": max(0, int((nxt.fire_at - now).total_seconds())),
            }
        return ipc.ok({
            "now": now.isoformat(timespec="seconds"),
            "ringing": ringing,
            "next": next_view,
            "backend": audio.available_backend(),
            "alarm_count": len(self.repo.alarms()),
            "timer_count": len(self.repo.timers()),
        })

    # -------------------------------------------------------------- helpers
    def _build_alarm(self, args: dict) -> Alarm:
        now = self.clock.now()
        text = (args.get("text") or "").strip()
        if not text:
            at = (args.get("at") or "").strip()
            if not at:
                raise ParseError("no time given")
            repeat = (args.get("repeat") or "").strip()
            text = f"{repeat} at {at}" if repeat else at
        parsed = parse(text, now)
        return Alarm(
            id=0,
            hour=parsed.hour, minute=parsed.minute, second=parsed.second,
            recurrence=parsed.recurrence,
            label=args.get("label", "") or "",
            snooze_seconds=args.get("snooze_seconds"),
            created_at=now.isoformat(timespec="seconds"),
        )

    def _alarm_snooze_default(self, alarm_id: int | None) -> int:
        if alarm_id is not None:
            alarm = self.repo.get_alarm(alarm_id)
            if alarm is not None and alarm.snooze_seconds:
                return alarm.snooze_seconds
        return self.cfg.default_snooze_seconds

    def _alarm_view(self, alarm: Alarm) -> dict:
        nf = next_fire(alarm, self.clock.now())
        view = alarm.to_dict()
        view["time"] = alarm.hhmm()
        view["repeat"] = alarm.recurrence.describe()
        view["next_fire"] = nf.isoformat(timespec="seconds") if nf else None
        return view

    def _timer_view(self, timer: Timer) -> dict:
        remaining = int((timer.fires_at_dt() - self.clock.now()).total_seconds())
        view = timer.to_dict()
        view["remaining_seconds"] = max(0, remaining)
        view["duration"] = _fmt_duration(timer.duration_seconds)
        return view


# --------------------------------------------------------------------------- #
# Process management (used by the CLI)
# --------------------------------------------------------------------------- #
def is_running() -> bool:
    """True if a daemon is reachable on the socket."""
    return ipc.is_listening(socket_path())


def read_pid() -> int | None:
    try:
        return int(pid_path().read_text().strip())
    except (OSError, ValueError):
        return None


def spawn_detached() -> None:
    """Launch the daemon in a new session, detached from this terminal."""
    ensure_dirs()
    import clockcli  # locate the package so the child can import it

    pkg_parent = str(Path(clockcli.__file__).resolve().parent.parent)
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = pkg_parent + (os.pathsep + existing if existing else "")

    logf = open(log_path(), "a")  # noqa: SIM115 - handed to the child process
    subprocess.Popen(
        [sys.executable, "-m", "clockcli.daemon"],
        stdin=subprocess.DEVNULL, stdout=logf, stderr=logf,
        start_new_session=True, close_fds=True, env=env,
    )


def stop_running(wait: float = 3.0) -> bool:
    """Ask a running daemon to shut down and wait for it to actually exit.

    Returns True if a daemon was asked to stop.  Waiting for full teardown
    avoids a race where a follow-up command connects to a socket that is being
    torn down.
    """
    stopped = False
    if is_running():
        try:
            ipc.request(socket_path(), "shutdown")
            stopped = True
        except ipc.IpcError:
            pass
    if not stopped:
        pid = read_pid()
        if pid is None:
            return False
        try:
            os.kill(pid, signal.SIGTERM)
            stopped = True
        except OSError:
            return False

    deadline = time.monotonic() + wait
    while is_running() and time.monotonic() < deadline:
        time.sleep(0.05)
    return stopped


def run_foreground() -> None:
    """Run the daemon in the current process (entry for ``-m clockcli.daemon``)."""
    ensure_dirs()
    if is_running():
        print("clockd is already running", file=sys.stderr)
        return
    Daemon().serve_forever()


def main() -> None:  # console-script entry point ``clockd``
    run_foreground()


if __name__ == "__main__":
    run_foreground()
