"""Rich rendering for the CLI.

Kept apart from :mod:`clockcli.cli` so the command wiring stays declarative and
the presentation (tables, panels, colours, relative-time formatting) lives in
one place.
"""

from __future__ import annotations

from datetime import datetime

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

console = Console()
err_console = Console(stderr=True)


# --------------------------------------------------------------------------- #
# Time formatting
# --------------------------------------------------------------------------- #
def humanize_seconds(total: float) -> str:
    total = int(max(0, total))
    if total < 60:
        return f"{total}s"
    d, rem = divmod(total, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d}d")
    if h:
        parts.append(f"{h}h")
    if m and not d:
        parts.append(f"{m}m")
    return " ".join(parts) or "0m"


def format_next_fire(iso: str | None, now: datetime | None = None) -> Text:
    if not iso:
        return Text("—", style="dim")
    now = now or datetime.now()
    when = datetime.fromisoformat(iso)
    delta = (when - now).total_seconds()
    if delta < 0:
        return Text("overdue", style="yellow")
    day = "today" if when.date() == now.date() else when.strftime("%a %d %b")
    label = f"{day} {when.strftime('%H:%M')}  ·  in {humanize_seconds(delta)}"
    return Text(label)


def format_mmss(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #
def alarms_table(alarms: list[dict]) -> Table:
    table = Table(title="Alarms", title_style="bold cyan", header_style="bold")
    table.add_column("ID", justify="right", style="cyan", no_wrap=True)
    table.add_column("Time", style="bold")
    table.add_column("Repeat")
    table.add_column("Label")
    table.add_column("Next")
    table.add_column("", justify="center")  # on/off indicator

    for a in alarms:
        enabled = a.get("enabled", True)
        state = Text("●", style="green") if enabled else Text("○", style="dim")
        next_cell = (format_next_fire(a.get("next_fire"))
                     if enabled else Text("off", style="dim"))
        row_style = "" if enabled else "dim"
        table.add_row(
            str(a["id"]), a.get("time", ""), a.get("repeat", ""),
            a.get("label", "") or Text("—", style="dim"),
            next_cell, state, style=row_style,
        )
    return table


def timers_table(timers: list[dict]) -> Table:
    table = Table(title="Timers", title_style="bold magenta", header_style="bold")
    table.add_column("ID", justify="right", style="magenta", no_wrap=True)
    table.add_column("Label")
    table.add_column("Duration")
    table.add_column("Remaining", style="bold")

    for t in timers:
        remaining = t.get("remaining_seconds", 0)
        style = "bold yellow" if remaining <= 10 else ""
        table.add_row(
            str(t["id"]), t.get("label", "") or Text("—", style="dim"),
            t.get("duration", ""),
            Text(format_mmss(remaining), style=style),
        )
    return table


# --------------------------------------------------------------------------- #
# Panels
# --------------------------------------------------------------------------- #
def status_panel(status: dict) -> Panel:
    lines: list[Text] = []
    ringing = status.get("ringing")
    if ringing:
        lines.append(Text(f"🔔 RINGING NOW: {ringing['title']}",
                          style="bold white on red"))
        lines.append(Text(f"   since {ringing.get('since', '')}", style="dim"))
        lines.append(Text("   `clock dismiss` to stop · `clock snooze` to snooze",
                          style="dim"))
    nxt = status.get("next")
    if nxt:
        when = format_next_fire(nxt["fire_at"])
        kind = nxt["kind"]
        lines.append(Text.assemble(
            (f"Next {kind}: ", "bold"), (nxt["title"] + "  ", "cyan"), when,
        ))
    else:
        lines.append(Text("No upcoming alarms or timers.", style="dim"))

    footer = Text.assemble(
        ("alarms ", "dim"), (str(status.get("alarm_count", 0)), "cyan"),
        ("  timers ", "dim"), (str(status.get("timer_count", 0)), "magenta"),
        ("  audio ", "dim"),
        (str(status.get("backend") or "bell-only"), "green"),
    )
    lines.append(Text(""))
    lines.append(footer)

    body = Text("\n").join(lines)
    style = "red" if ringing else "cyan"
    return Panel(body, title="clock", border_style=style, expand=False)


def success(message: str) -> None:
    console.print(Text.assemble(("✓ ", "green bold"), message))


def error(message: str) -> None:
    err_console.print(Text.assemble(("✗ ", "red bold"), (message, "red")))
