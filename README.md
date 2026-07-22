# clock — a CLI alarm clock

A command-line alarm clock built around a **client–daemon architecture**: a
background daemon owns scheduling and sound, and the `clock` CLI is a thin
client that talks to it over a Unix socket. Because the daemon is detached from
your terminal, **alarms ring even after you close the shell** — the way a real
alarm clock should behave.

```
$ clock set "every weekday at 6:30" --label Gym
✓ alarm #1 set for 06:30 (weekdays) — Gym

$ clock set "in 20 minutes" -l Standup
✓ alarm #2 set for 15:10 (2026-07-22) — Standup

$ clock list
                             Alarms
┏━━━━┳━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━┓
┃ ID ┃ Time  ┃ Repeat   ┃ Label    ┃ Next                        ┃   ┃
┡━━━━╇━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━┩
│  2 │ 15:10 │ 2026-... │ Standup  │ today 15:10 · in 20m        │ ● │
│  1 │ 06:30 │ weekdays │ Gym      │ Thu 23 Jul 06:30 · in 15h   │ ● │
└────┴───────┴──────────┴──────────┴─────────────────────────────┴───┘
```

## Highlights

- **Client–daemon design.** The daemon (`clockd`) persists in the background and
  owns the single source of truth. The CLI connects per-command over an
  `AF_UNIX` socket with a small newline-delimited JSON protocol. The daemon is
  auto-spawned on first use, so you never think about it.
- **Natural-language scheduling.** `clock set "every weekday at 6:30"`,
  `"tomorrow 7am"`, `"in 90s"`, `"weekends at 9"`, `"every mon,wed,fri at 6"`.
  A hand-written parser (no heavy dependency) — see [`nlp.py`](src/clockcli/nlp.py).
- **Gradual fade-in + escalation.** The alarm tone is *synthesized in pure
  Python* and its volume ramps up gently. If you ignore it, it escalates: full
  volume → desktop notification → spoken announcement.
- **Recurrence & snooze.** One-shot, daily, weekdays, weekends, or a custom set
  of days. Snooze the ringing alarm; dismiss it when you're up.
- **Countdown timers**, including a live-updating `--watch` view.
- **Robust by construction.** Atomic JSON persistence, an injected clock for
  deterministic tests, missed-alarm recovery after suspend, and graceful
  degradation when no audio backend is present.

## Architecture

```
 clock (CLI client · Typer + Rich)
        │  JSON request / reply over
        ▼  a Unix domain socket
 clockd (daemon)
   ├── IpcServer        accept loop, dispatches _cmd_* handlers
   ├── Scheduler        computes the soonest fire, waits interruptibly, fires
   ├── Ringer           fade-in synthesis + escalating wake actions
   ├── Repository       atomic JSON store (alarms + timers)
   └── Clock            injected time source (real / fake)
```

Dependency direction flows one way: `cli → ipc → daemon → scheduler/ringer →
repository/recurrence/models`. The time source is injected everywhere, so the
scheduler and parser are fully deterministic under test.

| Module | Role |
|--------|------|
| [`cli.py`](src/clockcli/cli.py) | Typer client; marshals commands to the daemon |
| [`daemon.py`](src/clockcli/daemon.py) | Process lifecycle + `_cmd_*` dispatch |
| [`ipc.py`](src/clockcli/ipc.py) | Unix-socket JSON protocol (client + server) |
| [`scheduler.py`](src/clockcli/scheduler.py) | Fire-time computation and firing |
| [`ringer.py`](src/clockcli/ringer.py) | Ring-state machine, fade-in, escalation |
| [`audio.py`](src/clockcli/audio.py) | PCM synthesis + backend detection + TTS/notify |
| [`nlp.py`](src/clockcli/nlp.py) | Natural-language time/recurrence parser |
| [`recurrence.py`](src/clockcli/recurrence.py) | Next-occurrence logic |
| [`repository.py`](src/clockcli/repository.py) | Atomic JSON persistence |
| [`models.py`](src/clockcli/models.py) | `Alarm` / `Timer` / `Recurrence` |
| [`config.py`](src/clockcli/config.py) | XDG paths + tunable defaults |
| [`clock.py`](src/clockcli/clock.py) | `SystemClock` / `FakeClock` |

## Install

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e .
```

Requires Python ≥ 3.11. Audio uses whichever backend is available
(`paplay`, `pw-play`, `aplay`, or `ffplay`); desktop escalation uses
`notify-send` and `spd-say`/`say` when present. With none of these, the alarm
still fires and escalates visually — it just can't make sound.

## Usage

```bash
# Alarms
clock set "every weekday at 6:30" --label Gym
clock set --at 07:00 --repeat daily --label Wake
clock set "in 20 minutes" -l Standup
clock set "07:00" -l Wake --snooze 5m   # per-alarm snooze length override
clock list
clock disable 1        # keep it but turn it off
clock enable 1
clock rm 2

# When it rings
clock snooze --for 9m
clock dismiss

# Timers
clock timer 10m --label Tea
clock timers --watch   # live countdown
clock rmtimer 1

# What's going on
clock status

# Daemon (usually automatic)
clock daemon start|stop|status|restart
```

Any command supports `--help`, and `python -m clockcli …` is equivalent to `clock …`.

### Command reference

Every command and option, at a glance:

| Command | What it does |
|---|---|
| `clock set "<phrase>" [-l NAME] [--snooze DUR]` | Create an alarm from natural language — e.g. `"every weekday at 6:30"`, `"tomorrow 7am"`, `"in 20 min"`, `"weekends at 9"`, `"every mon,wed,fri at 6"`. |
| `clock set --at HH:MM [--repeat R] [-l NAME] [--snooze DUR]` | Create an alarm with explicit flags. `R` = `daily` \| `weekdays` \| `weekends` \| a day list like `mon,wed,fri`. `--snooze` overrides the default snooze length for this alarm. |
| `clock list` | Show all alarms: id, time, repeat, label, next fire, and on/off state. |
| `clock enable <id>` / `clock disable <id>` | Turn an alarm on / off without deleting it. |
| `clock rm <id>` | Delete an alarm. |
| `clock snooze [--for DUR]` | Snooze the currently ringing alarm (default from config or the alarm's own `--snooze`). |
| `clock dismiss` | Stop the currently ringing alarm. |
| `clock timer <DUR> [-l NAME]` | Start a countdown timer — `10m`, `1h30m`, `90s`. |
| `clock timers [--watch]` | List active timers; `--watch` shows a live-updating countdown. |
| `clock rmtimer <id>` | Cancel a timer. |
| `clock status` | Show what's ringing right now and what's next, plus the active audio backend. |
| `clock daemon start` \| `stop` \| `status` \| `restart` | Manage the background daemon (normally auto-started for you). |

Durations (`DUR`) accept `10m`, `1h30m`, `90s`, or a bare number (minutes).

### Configuration

Optional `~/.config/clockcli/config.toml` (all keys optional):

```toml
[clock]
tone_hz = 660.0
fade_in_seconds = 8.0
default_snooze_seconds = 540
escalate_notify_seconds = 30.0
escalate_speak_seconds = 60.0
enable_notifications = true
enable_speech = true
```

State lives in `~/.local/share/clockcli/alarms.json`; the socket/pid live under
`$XDG_RUNTIME_DIR/clockcli/`.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Tests are deterministic — a `FakeClock` removes wall-clock timing and a
`NullPlayer` removes real audio — covering the parser, recurrence math, atomic
persistence, the IPC round-trip, and the scheduler (including recurring
reschedule, one-shot cleanup, snooze, and missed-alarm-on-resume).

## Design notes & trade-offs

- **Why a daemon rather than a foreground `sleep` loop?** An alarm must survive
  the terminal closing and must react instantly to changes. The daemon is the
  single owner of state and sound (so nothing double-rings) and waits on a
  `threading.Event`, so `set`/`snooze`/`dismiss` take effect immediately instead
  of on a poll interval.
- **Why synthesize audio?** No asset files to ship, and per-chunk amplitude
  control is what makes the fade-in possible. Samples are computed from an
  absolute index to keep phase continuous (no clicks between chunks).
- **Missed alarms.** Each pass recomputes from the wall clock relative to the
  last processed instant, so an alarm whose time passed during suspend fires on
  resume rather than being lost, while normal ticks never double-fire.
- **POSIX first.** Uses `AF_UNIX` and `start_new_session`. A Windows port would
  swap the transport for a loopback TCP socket — a clean, localized change.

### Possible extensions

A dismissal *challenge* (solve a puzzle to silence the alarm) drops in at the
`dismiss` handler; pluggable custom wake actions (run a command, read the
weather) slot into the ringer's escalation stages.
