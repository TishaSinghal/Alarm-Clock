"""The ``clock`` command-line client.

Thin by design: every command marshals its arguments into a JSON request,
sends it to the daemon over the socket, and renders the reply.  The daemon owns
all state and logic; the CLI owns none.  If no daemon is running, the client
transparently spawns one (detached) before issuing commands that need it.
"""

from __future__ import annotations

import time
from typing import List, Optional

import typer
from rich.live import Live

from . import daemon, ipc, nlp, render
from .config import socket_path

app = typer.Typer(
    add_completion=True,
    no_args_is_help=True,
    help="A CLI alarm clock. Alarms fire from a background daemon, so they ring "
         "even after you close the terminal.",
)
daemon_app = typer.Typer(help="Manage the background daemon.")
app.add_typer(daemon_app, name="daemon")

_DAEMON_START_TIMEOUT = 4.0


# --------------------------------------------------------------------------- #
# Daemon plumbing
# --------------------------------------------------------------------------- #
def _ensure_daemon() -> None:
    if daemon.is_running():
        return
    daemon.spawn_detached()
    deadline = time.monotonic() + _DAEMON_START_TIMEOUT
    while time.monotonic() < deadline:
        if daemon.is_running():
            return
        time.sleep(0.1)


def _request(cmd: str, args: dict | None = None, ensure: bool = True) -> dict:
    if ensure:
        _ensure_daemon()
    try:
        reply = ipc.request(socket_path(), cmd, args or {})
    except ipc.IpcError as exc:
        render.error(f"cannot reach the clock daemon: {exc}")
        raise typer.Exit(1)
    if not reply.get("ok"):
        render.error(reply.get("error", "unknown error"))
        raise typer.Exit(1)
    return reply.get("data") or {}


def _parse_duration_or_exit(text: str) -> int:
    try:
        return nlp.parse_duration(text)
    except nlp.ParseError as exc:
        render.error(str(exc))
        raise typer.Exit(1)


# --------------------------------------------------------------------------- #
# Alarm commands
# --------------------------------------------------------------------------- #
@app.command("set")
def set_alarm(
    spec: Optional[List[str]] = typer.Argument(
        None, help='Natural language, e.g. "every weekday at 6:30" or "in 20 min".'),
    at: Optional[str] = typer.Option(None, "--at", help="Explicit time, e.g. 06:30."),
    repeat: Optional[str] = typer.Option(
        None, "--repeat", "-r",
        help="daily | weekdays | weekends | mon,wed,fri (used with --at)."),
    label: str = typer.Option("", "--label", "-l", help="A name for the alarm."),
    snooze: Optional[str] = typer.Option(
        None, "--snooze", help="Per-alarm snooze length, e.g. 9m."),
):
    """Create an alarm from natural language or explicit --at/--repeat flags."""
    text = " ".join(spec).strip() if spec else ""
    args: dict = {"label": label}
    if text:
        args["text"] = text
    elif at:
        args["at"] = at
        args["repeat"] = repeat or ""
    else:
        render.error('give a time, e.g. clock set "07:00" or clock set --at 07:00')
        raise typer.Exit(1)
    if snooze:
        args["snooze_seconds"] = _parse_duration_or_exit(snooze)

    data = _request("add_alarm", args)
    render.success(
        f"alarm #{data['id']} set for {data['time']} ({data['repeat']})"
        + (f" — {data['label']}" if data.get("label") else "")
    )
    render.console.print(render.alarms_table([data]))


@app.command("list")
def list_alarms():
    """List all alarms."""
    data = _request("list_alarms")
    alarms = data.get("alarms", [])
    if not alarms:
        render.console.print("[dim]No alarms set. Try:[/] clock set \"07:00\" -l Wake")
        return
    render.console.print(render.alarms_table(alarms))


@app.command("rm")
def remove_alarm(alarm_id: int = typer.Argument(..., help="Alarm ID from `clock list`.")):
    """Delete an alarm."""
    _request("remove_alarm", {"id": alarm_id})
    render.success(f"removed alarm #{alarm_id}")


@app.command("enable")
def enable(alarm_id: int = typer.Argument(...)):
    """Enable an alarm."""
    data = _request("set_enabled", {"id": alarm_id, "enabled": True})
    render.success(f"alarm #{alarm_id} enabled")
    render.console.print(render.alarms_table([data]))


@app.command("disable")
def disable(alarm_id: int = typer.Argument(...)):
    """Disable an alarm without deleting it."""
    _request("set_enabled", {"id": alarm_id, "enabled": False})
    render.success(f"alarm #{alarm_id} disabled")


@app.command("snooze")
def snooze(
    for_: Optional[str] = typer.Option(
        None, "--for", "-f", help="Snooze length, e.g. 9m (default from config)."),
):
    """Snooze the currently ringing alarm."""
    args: dict = {}
    if for_:
        args["seconds"] = _parse_duration_or_exit(for_)
    data = _request("snooze", args)
    render.success(
        f"snoozed for {render.humanize_seconds(data['seconds'])} "
        f"(rings again at {data['fire_at'][11:16]})"
    )


@app.command("dismiss")
def dismiss():
    """Stop the currently ringing alarm."""
    data = _request("dismiss")
    if data.get("dismissed"):
        render.success("alarm dismissed")
    else:
        render.console.print("[dim]nothing was ringing[/]")


# --------------------------------------------------------------------------- #
# Timer commands
# --------------------------------------------------------------------------- #
@app.command("timer")
def add_timer(
    duration: str = typer.Argument(..., help="e.g. 10m, 1h30m, 90s."),
    label: str = typer.Option("", "--label", "-l"),
):
    """Start a countdown timer."""
    seconds = _parse_duration_or_exit(duration)
    data = _request("add_timer", {"seconds": seconds, "label": label})
    render.success(
        f"timer #{data['id']} started for {data['duration']}"
        + (f" — {data['label']}" if data.get("label") else "")
    )


@app.command("timers")
def list_timers(
    watch: bool = typer.Option(False, "--watch", "-w",
                               help="Live-updating countdown view."),
):
    """List active timers (optionally as a live countdown)."""
    if not watch:
        data = _request("list_timers")
        timers = data.get("timers", [])
        if not timers:
            render.console.print("[dim]No active timers. Try:[/] clock timer 10m")
            return
        render.console.print(render.timers_table(timers))
        return

    _ensure_daemon()
    with Live(refresh_per_second=4, console=render.console) as live:
        while True:
            data = _request("list_timers", ensure=False)
            timers = data.get("timers", [])
            live.update(render.timers_table(timers))
            if not timers:
                break
            time.sleep(0.25)


@app.command("rmtimer")
def remove_timer(timer_id: int = typer.Argument(..., help="Timer ID from `clock timers`.")):
    """Cancel a timer."""
    _request("remove_timer", {"id": timer_id})
    render.success(f"cancelled timer #{timer_id}")


# --------------------------------------------------------------------------- #
# Status
# --------------------------------------------------------------------------- #
@app.command("status")
def status():
    """Show what's ringing and what's next."""
    data = _request("status")
    render.console.print(render.status_panel(data))


# --------------------------------------------------------------------------- #
# Daemon management
# --------------------------------------------------------------------------- #
@daemon_app.command("start")
def daemon_start():
    """Start the background daemon."""
    if daemon.is_running():
        render.console.print("[dim]daemon already running[/]")
        return
    _ensure_daemon()
    if daemon.is_running():
        info = _request("ping", ensure=False)
        render.success(f"daemon started (pid {info['pid']}, audio {info['backend'] or 'bell-only'})")
    else:
        render.error("daemon failed to start; see the log for details")
        raise typer.Exit(1)


@daemon_app.command("stop")
def daemon_stop():
    """Stop the background daemon."""
    if daemon.stop_running():
        render.success("daemon stopped")
    else:
        render.console.print("[dim]daemon was not running[/]")


@daemon_app.command("status")
def daemon_status():
    """Report whether the daemon is running."""
    if daemon.is_running():
        try:
            reply = ipc.request(socket_path(), "ping")
            if reply.get("ok"):
                info = reply["data"]
                render.success(
                    f"daemon running (pid {info['pid']}, v{info['version']}, "
                    f"audio {info['backend'] or 'bell-only'})"
                )
                return
        except ipc.IpcError:
            pass  # racing a shutdown — fall through to "not running"
    render.console.print("[yellow]daemon is not running[/]")
    raise typer.Exit(1)


@daemon_app.command("restart")
def daemon_restart():
    """Restart the daemon."""
    daemon.stop_running()
    deadline = time.monotonic() + 3.0
    while daemon.is_running() and time.monotonic() < deadline:
        time.sleep(0.1)
    _ensure_daemon()
    render.success("daemon restarted")


if __name__ == "__main__":  # pragma: no cover
    app()
