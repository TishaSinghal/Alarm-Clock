# `clock` — Design Document

This document explains the design of `clock`: what it does, how it's built, and
**why each decision was made over the alternatives**. It's written in plain
language and arranged as a story — start from the simplest possible version, then
layer on each improvement and the reasoning behind it, then cover data,
concurrency, and testing.

**Contents**
1. [Overview](#1--overview)
2. [Design goals & the driving constraint](#2--design-goals--the-driving-constraint)
3. [The base: the simplest version, and why it's not enough](#3--the-base-the-simplest-version-and-why-its-not-enough)
4. [Architecture at a glance](#4--architecture-at-a-glance)
5. [Design decisions (each vs. its alternatives)](#5--design-decisions-each-vs-its-alternatives)
6. [Data model & persistence](#6--data-model--persistence)
7. [Concurrency model](#7--concurrency-model)
8. [Request lifecycle (end-to-end)](#8--request-lifecycle-end-to-end)
9. [Testing strategy](#9--testing-strategy)
10. [Known limitations & trade-offs](#10--known-limitations--trade-offs)
11. [Possible extensions](#11--possible-extensions)
12. [Decision cheat-sheet](#12--decision-cheat-sheet)
13. [Glossary](#13--glossary)

---

## 1 — Overview

`clock` is a command-line alarm clock and countdown timer. The interesting part
isn't the alarms themselves — it's the architecture. It's built as a **background
service (a daemon) with a thin command-line client that talks to it over a
socket**, the same shape as real scheduling systems like `cron` and `systemd`.

That single structural choice — driven by one requirement, that *alarms must fire
even after the terminal closes* — shapes everything else: how data is stored, how
scheduling works, how sound is produced, and how the system is tested.

---

## 2 — Design goals & the driving constraint

**The driving constraint:** an alarm must ring even after you close the terminal
that set it. This is what separates an *alarm clock* from a *reminder script*.

From that, the concrete goals:

- **Survivability** — alarms persist across terminal sessions, daemon restarts,
  and reboots.
- **Correctness under a messy world** — fire on time; recover from laptop suspend
  and clock changes instead of silently missing an alarm.
- **Responsiveness** — adding, snoozing, or dismissing an alarm takes effect
  immediately, not on a polling delay.
- **Robustness** — a bad command, a corrupt file, or a missing audio program must
  never crash the service.
- **Testability** — the hard parts (time-based scheduling, sound) must be
  verifiable deterministically, without waiting for real time or making noise.
- **A pleasant, self-managing UX** — natural-language input, readable output, and
  a daemon the user never has to think about.

Everything below is in service of these goals.

---

## 3 — The base: the simplest version, and why it's not enough

A minimal alarm clock looks like this:

```python
# The naive starting point — NOT what's built here.
import time, datetime
target = "06:30"
while True:
    now = datetime.datetime.now().strftime("%H:%M")
    if now == target:
        print("\a")        # terminal bell
        break
    time.sleep(10)         # check again in 10 seconds
```

It loops, wakes every 10 seconds, checks the time, and beeps. It works — until
you look closely. Each flaw below maps directly to a later design decision:

| Flaw in the naive version | What it forces |
|---|---|
| Close the terminal → the process dies → no alarm. | A **background daemon** (§5.1) |
| The alarm lives in a variable; a restart forgets it. | **Persistence** (§5.3, §6) |
| "Check every 10 seconds" wastes CPU and can be up to 10s late. | **Event-driven scheduling** (§5.4) |
| The only way to set a time is to edit code. | A **CLI** + **natural-language parsing** (§5.5, §5.7) |
| One quiet beep is easy to sleep through. | **Synthesized sound with fade-in + escalation** (§5.6) |
| No way to test it without waiting until 6:30am. | An **injected clock** (§5.8) |

The rest of the design is the set of decisions that turn this naive loop into a
robust service.

---

## 4 — Architecture at a glance

Two programs. The **client** holds no state; the **daemon** holds all of it.

```
 clock  (CLI client · Typer + Rich)
        │  one JSON request / reply per command,
        ▼  over a Unix domain socket
 clockd (daemon — the single source of truth)
   ├── IpcServer     accept loop; dispatches commands to handlers
   ├── Scheduler     computes the soonest fire time; waits interruptibly; fires
   ├── Ringer        fade-in sound synthesis + escalating wake actions
   ├── Repository    atomic JSON store for alarms & timers
   └── Clock         injected time source (real in prod, fake in tests)
```

Dependencies flow one direction, which keeps each layer independently
understandable and testable:

```
cli → ipc → daemon → scheduler / ringer → repository / recurrence / nlp / models
```

| Module | Responsibility |
|--------|----------------|
| `cli.py` | The client. Formats commands into requests, renders replies. Holds no state. |
| `daemon.py` | Process lifecycle (spawn, detach, shutdown) + command dispatch. |
| `ipc.py` | The Unix-socket JSON protocol (both client and server sides). |
| `scheduler.py` | Decides *when* to fire; the interruptible wait loop. |
| `ringer.py` | The ring state machine: fade-in, escalation, snooze/dismiss. |
| `audio.py` | Sound synthesis, audio-backend detection, desktop notify / TTS. |
| `nlp.py` | Turns phrases ("every weekday at 6:30") into structured alarms. |
| `recurrence.py` | Computes an alarm's next occurrence. |
| `repository.py` | Loads/saves the JSON store atomically. |
| `models.py` | The data types: `Alarm`, `Timer`, `Recurrence`. |
| `config.py` | File locations (XDG) and tunable defaults. |
| `clock.py` | `SystemClock` (real) and `FakeClock` (tests). |
| `render.py` | Rich tables, panels, and relative-time formatting. |

---

## 5 — Design decisions (each vs. its alternatives)

Each decision follows the same shape: **the problem, the decision, the
alternatives, why this choice is better, and the resulting benefit.**

### 5.1 — A background service (the daemon)

A **daemon** is a program that keeps running in the background with no terminal
attached — like a shopkeeper who stays in the shop after the customers leave.

- **Problem:** an alarm that dies when the terminal closes is useless.
- **Decision:** split the app into `clockd` (the daemon that owns all state and
  makes sound) and `clock` (a thin client that just sends messages). The daemon
  is launched *detached* (`start_new_session`) so it belongs to no terminal.
- **Alternatives:**
  - *Foreground loop* — dies with the terminal. Fails the core requirement.
  - *cron / systemd timer* — can run jobs on a schedule, but they're clumsy for
    *interactive* control (snooze, "what's ringing now?", live countdown) and tie
    the app to a specific OS's tooling.
- **Why better:** it's the only option that both survives the terminal **and**
  stays interactive and self-contained. A single owner of state means two
  terminals can never double-ring.
- **Benefit:** set an alarm, close the shell, open a new one hours later — it
  still fires. (Verified: the daemon kept the same PID across separate shells.)

### 5.2 — How the two programs talk (IPC over a Unix socket)

**IPC** = inter-process communication. A **socket** is a private channel between
two programs; a **Unix domain socket** only works within one machine.

- **Problem:** the client and daemon are separate processes that must exchange
  commands and replies.
- **Decision:** a Unix domain socket carrying **newline-delimited JSON** — each
  message is one line of JSON. Request `{"cmd","args"}` → reply
  `{"ok", "data"/"error"}`.
- **Alternatives:**
  - *Shared file + polling* — laggy (changes noticed only on the next poll) and
    racy (simultaneous writes).
  - *An HTTP server* — overkill for local-only messaging, and it opens a network
    port to secure.
  - *OS signals* — can nudge a process but can't carry structured data like "set
    an alarm for 6:30 labelled Gym."
- **Why better:** a socket is instant, two-way, and structured, with no network
  exposure. Line-delimited JSON is trivial to inspect and to unit-test.
- **Benefit:** commands feel immediate, and the whole protocol is testable
  in-memory without a real terminal.

### 5.3 — Remembering alarms (persistence + atomic writes)

- **Problem:** state that lives only in memory is lost on restart or reboot.
- **Decision:** save alarms and timers to a single JSON file, written
  **atomically**: write a temp file, flush it to disk, then *rename* it over the
  real file. A rename is instant and all-or-nothing. (No database — the brief
  forbade one, and JSON is the right size for this data.)
- **Alternatives:**
  - *Write the file in place* — a crash mid-write corrupts the file and loses
    everything.
  - *SQLite / a database* — heavier than needed, and disallowed here.
  - *Python `pickle`* — not human-readable and unsafe to load from untrusted
    sources.
- **Why better:** the rename guarantees the on-disk file is always either the
  complete old version or the complete new one — never a corrupt mix. JSON stays
  human-readable and inspectable.
- **Benefit:** alarms survive crashes and reboots. (A test loads deliberately
  corrupt JSON and confirms the app starts clean instead of crashing.)

### 5.4 — Deciding *when* to ring (the scheduler)

This is the core of the system.

- **Problem:** with several alarms (some daily, some one-off), when should the
  daemon wake to ring?
- **Decision:** **event-driven** scheduling. Instead of checking constantly, the
  daemon computes the *single soonest* fire time and sleeps exactly until then.
  Three refinements make it robust:
  1. **Interruptible sleep.** A `threading.Event` acts as a "wake up" button.
     Adding, deleting, or snoozing presses it, so the scheduler instantly
     recomputes rather than waiting out a stale sleep.
  2. **A 30-second sleep cap.** Even with nothing due for hours, it never sleeps
     longer than 30s at a stretch, so it self-corrects after suspend or a
     daylight-saving jump instead of drifting.
  3. **Missed-alarm recovery.** If an alarm's time passed while the machine was
     suspended, the next pass notices "this was due between my last check and
     now" and fires it, rather than silently skipping.

  The *decision* logic is a pure function (`tick()`) separated from the *waiting*
  loop — the split that makes the scheduler unit-testable.
- **Alternatives:**
  - *Poll every second* — simpler but wasteful and less precise.
  - *A library like APScheduler* — capable, but a heavy dependency that hides the
    logic, and the custom behaviors here (instant reaction to edits, missed-alarm
    recovery) are awkward to bolt onto it.
- **Why better:** near-zero idle cost, to-the-second accuracy, instant reaction
  to changes, and correct behavior across suspend/clock changes.
- **Benefit:** alarms fire on time, the app uses no CPU while idle, and a closed
  laptop lid doesn't make you miss an alarm.

### 5.5 — The command-line interface (Typer + Rich)

- **Problem:** the naive version required editing code; users need commands.
- **Decision:** build the CLI with **Typer** (functions become commands, with
  automatic `--help` and completion) and **Rich** (tables, colors, a live
  countdown). The CLI is deliberately thin and **auto-spawns the daemon** if it
  isn't running.
- **Alternatives:**
  - *`argparse`* — no dependency, but much more boilerplate and plain output.
  - *Hand-rolled argument parsing* — reinventing a solved problem.
- **Why better:** Typer removes boilerplate and gives professional help/completion
  for free; Rich makes output readable at a glance. Least code, best result.
- **Benefit:** it looks and behaves like a polished tool, and the user never has
  to manage the background service.

### 5.6 — Sound that actually wakes you (synthesis + fade-in + escalation)

- **Problem:** a single terminal beep is easy to ignore; shipping audio files is
  clunky and gives no control over how volume changes.
- **Decision:** three parts.
  1. **Synthesize the tone in pure Python.** Sound is just numbers describing a
     wave (**PCM**); the chime is computed and streamed to whatever audio player
     exists. No audio files shipped.
  2. **Fade-in.** Because every sample is computed, the volume can start low and
     ramp up over several seconds.
  3. **Escalation.** The longer it's ignored, the more insistent it becomes:
     gentle fading chime → full volume + faster beeps + **desktop notification**
     → + **spoken announcement**.

  It also tries several audio backends (`paplay`, `pw-play`, `aplay`, `ffplay`)
  and uses whichever is present; if none exist, it still escalates *visually*.
  (Samples are computed from an absolute wave position so chunks join seamlessly
  with no clicks.)
- **Alternatives:**
  - *Terminal bell only* — quiet, single, and unavailable from a daemon with no
    terminal.
  - *Bundle and play an audio file* — no easy fade-in without extra tooling, plus
    an asset to ship and license.
  - *A big audio library* — a heavy dependency for something the standard library
    plus existing system tools already handle.
- **Why better:** generating the sound gives total control (which is what makes
  fade-in and escalation possible) with no asset files and no heavy dependency,
  and the fallback chain works across different audio setups and degrades safely.
- **Benefit:** gentle for light sleepers, unmissable for heavy ones, and it runs
  anywhere without bundling media.

### 5.7 — Understanding human time (natural-language parser)

- **Problem:** people say "every weekday at 6:30" or "in 20 minutes," not
  `06:30 recurrence=WEEKDAYS`.
- **Decision:** a small, hand-written parser that converts everyday phrases into
  structured data. It handles clock times (`6:30`, `7am`, `noon`), relative times
  (`in 20 minutes`, `1h30m`), day words (`tomorrow 7am`), and repeats (`every
  weekday at 6:30`, `weekends at 9`, `every mon,wed,fri at 6`). It works in
  layers: peel off a duration, then a repeat, then a day word, then the time.
- **Alternatives:**
  - *A library like `dateparser`* — powerful but a large, sometimes
    unpredictable dependency.
  - *Rigid flags only* (`--at`, `--repeat`) — kept as an option, but far less
    friendly as the primary interface.
- **Why better:** predictable, fully testable, and dependency-free; every phrase's
  interpretation is explicit and controllable.
- **Benefit:** setting an alarm feels natural, while explicit flags remain
  available when you want zero ambiguity.

### 5.8 — The invisible decision: an injected clock

- **Problem:** how do you test an alarm clock without waiting until 6:30am, or
  test suspend-recovery without actually suspending the machine?
- **Decision:** nothing calls `datetime.now()` directly. Everything asks an
  injected **`Clock`** object for the time. Production uses `SystemClock`; tests
  use `FakeClock`, where time can be set and fast-forwarded. This is **dependency
  injection** — the code receives its clock instead of reaching for the real one.
- **Alternatives:**
  - *Call `datetime.now()` everywhere* — normal-looking, but makes time logic
    nearly impossible to test without slow, flaky "sleep and hope" tests.
  - *Monkey-patch the clock in tests* — brittle and ugly.
- **Why better:** the entire scheduler becomes testable instantly and
  deterministically — "fires on time," "recurring rolls to tomorrow," "missed
  alarm fires on resume," "snooze reschedules" all run in milliseconds.
- **Benefit:** fast, reliable tests for the trickiest part of the system, and a
  clean separation between logic and the environment.

---

## 6 — Data model & persistence

Three plain data types, kept free of behavior so they're easy to reason about and
serialize:

- **`Alarm`** — a time (`hour`, `minute`, optional `second` for precise one-offs),
  a `Recurrence`, a label, an enabled flag, and an optional per-alarm snooze
  length.
- **`Recurrence`** — `once` (optionally pinned to a date), `daily`, `weekdays`,
  `weekends`, or a `custom` set of weekdays.
- **`Timer`** — an absolute fire time plus its original duration.

Persistence lives in `repository.py`. The store is one JSON document with the
alarm/timer lists and the next-ID counters. IDs are small integers for
CLI-friendliness (`clock rm 3`), and the counters are persisted so an ID is never
reused after a deletion. All writes go through the atomic temp-file-then-rename
path (§5.3). A corrupt or unreadable store degrades to "start empty" rather than
crashing.

**File locations** follow the XDG convention: state in
`~/.local/share/clockcli/alarms.json`, config in
`~/.config/clockcli/config.toml`, and the socket/pid under `$XDG_RUNTIME_DIR`.

---

## 7 — Concurrency model

The daemon runs a few cooperating threads; the client is single-threaded.

| Thread | Role |
|--------|------|
| **Main** | Sets up everything, then waits on a shutdown event; performs teardown on signal or `shutdown` command. |
| **Scheduler** | The event-driven wait/fire loop; woken early via a `threading.Event`. |
| **IPC server** | An accept loop that handles one request at a time (commands are fast). |
| **Ringer** | Exists only while an alarm is ringing; streams audio and runs escalation. |

Shared state is guarded so threads can't corrupt it: the repository uses a
re-entrant lock, and the scheduler's snooze list and the ringer's state each have
their own lock. Coordination between "a command changed something" and "the
scheduler should recompute" happens through the scheduler's wake event, so there's
no busy-waiting.

Two deliberate safety choices: command handling is wrapped so any exception
becomes a clean error reply (a bad command can't crash the daemon), and
`shutdown` only *signals* the main thread to tear down — it never tries to stop
the IPC thread from within itself (which would deadlock).

---

## 8 — Request lifecycle (end-to-end)

What happens when you run `clock set "in 20 minutes" -l Standup`:

1. The `clock` client parses the command line with Typer.
2. It checks whether the daemon is reachable; if not, it spawns it detached and
   waits briefly for the socket to come up.
3. It sends `{"cmd":"add_alarm","args":{"text":"in 20 minutes","label":"Standup"}}`
   over the Unix socket.
4. The daemon parses "in 20 minutes" into a one-off alarm 20 minutes from now
   (using its injected clock), saves it to the JSON store atomically, and presses
   the scheduler's wake event.
5. The scheduler recomputes the soonest fire time and sleeps exactly until then.
6. The daemon replies with the created alarm; the client prints a confirmation
   table.
7. Twenty minutes later the scheduler fires it → the ringer starts a fading-in
   chime that escalates if ignored → the user runs `clock dismiss` → because the
   alarm is a one-off, it's removed from the store.

---

## 9 — Testing strategy

Two things make an alarm clock hard to test: **time** (you can't wait) and
**sound** (you don't want noise). Both are removed by design:

- **`FakeClock`** gives tests total control over time.
- **`NullPlayer`** swallows audio so tests are silent.

The result is a suite of **79 tests that runs in ~3 seconds** with no waiting and
no beeps.

| Area | What it verifies |
|---|---|
| Parser | Many phrases parse correctly; nonsense is rejected cleanly. |
| Recurrence | "Next occurrence" is correct for every repeat type across week boundaries. |
| Repository | Round-trips to disk; IDs aren't reused; corrupt files don't crash; temp files are cleaned up. |
| IPC | The client↔daemon protocol round-trips; a crashing handler becomes a clean error. |
| Scheduler | Fires on time; recurring rolls to the next day; one-offs are deleted; **a missed alarm fires on resume**; snooze reschedules; disabled alarms never fire. |
| Audio | The fade-in volume genuinely rises over time; escalation stages advance. |

Two real bugs were caught by this process rather than by reading code:
- A **regex edge case** that silently broke compact durations like `1h30m` —
  caught by a table-driven parser test.
- A **shutdown race** where `daemon stop` returned before teardown finished, so a
  following `status` hit a half-dead socket — caught by running the commands in
  sequence, then fixed by making `stop` wait for full teardown.

Beyond the unit suite, the live path was checked by hand: real audio played
through the detected backend; an alarm fired, was snoozed, re-fired, and
dismissed; the one-off auto-deleted while recurring alarms remained; and the
daemon kept the same PID across separate terminal sessions.

---

## 10 — Known limitations & trade-offs

Stated honestly, because the difference between "tested" and "works" matters:

- **The ringer's background loop is not automatically tested.** The pure sound
  math is tested and the live path was exercised once by hand, but the threaded
  loop (pacing, escalation timing, backend-death fallback) has no automated
  coverage. This is the weakest spot.
- **No daylight-saving / timezone handling.** Times are naive local times; an
  alarm around a DST transition could double-fire or be skipped. This should
  either be fixed or documented as a deliberate non-goal.
- **Missed-alarm recovery is proven against a fake clock jump, not a real
  suspend.** The logic is correct; it hasn't been exercised on actual hardware
  suspend.
- **Coincident alarms** in the same second: only one rings; the other is skipped
  (documented and accepted, not a silent surprise).
- **Unbounded frame read.** The socket reader accumulates until a newline with no
  size cap — fine for a trusted local socket, not for hostile input.
- **POSIX-only transport.** Uses `AF_UNIX` and `start_new_session`; Windows isn't
  supported as-is.

---

## 11 — Possible extensions

The architecture leaves clean seams for these:

- **A dismissal challenge** (solve a puzzle to silence the alarm) drops in at the
  `dismiss` handler.
- **Pluggable wake actions** (run a command, read the weather aloud) slot into the
  ringer's escalation stages.
- **A Windows port** swaps the Unix socket for a loopback TCP socket — a small,
  localized change because the transport is isolated behind `ipc.py`.

---

## 12 — Decision cheat-sheet

| Decision | Simple alternative | Why this choice |
|---|---|---|
| Background daemon | Foreground `sleep` loop | Survives the terminal closing |
| Own daemon | cron / systemd timer | Interactive + self-contained |
| Unix socket + JSON | Shared file + polling | Instant, two-way, no lag/races |
| Unix socket | HTTP server | No network port to expose/secure |
| JSON + atomic write | Write file in place | A crash can't corrupt the store |
| JSON file | SQLite / database | Right-sized; brief said no DB; readable |
| Event-driven schedule | Poll every second | Near-zero idle CPU, precise timing |
| Hand-written scheduler | APScheduler | Custom recovery logic; no heavy dep |
| Synthesized sound | Bundled audio file | Enables fade-in; no assets/heavy dep |
| Fade-in + escalation | Single beep | Gentle yet unmissable |
| Hand-written parser | `dateparser` | Predictable, testable, dependency-free |
| Injected clock | `datetime.now()` calls | Deterministic time-based tests |
| Typer + Rich | `argparse` | Less code, professional UX |

---

## 13 — Glossary

- **Daemon:** a program that runs in the background with no terminal attached.
- **Client–server:** one program (client) asks another (daemon/server) to do
  work; here both run on the same machine.
- **IPC:** inter-process communication — how two programs talk.
- **Socket:** a channel two programs use to exchange messages; a *Unix domain
  socket* only works within one computer.
- **Polling:** repeatedly checking "is it time yet?" on a fixed interval.
- **Event-driven:** wait until the exact moment something must happen, and allow
  being interrupted, instead of checking constantly.
- **PCM:** sound represented as a list of numbers describing the wave.
- **Atomic write:** save all-or-nothing (write a temp file, then rename) so a
  crash can't leave a half-written file.
- **Dependency injection:** give a piece of code the things it needs (like a
  clock) from outside, so tests can substitute fakes.
- **Recurrence:** an alarm's repeat pattern (daily, weekdays, custom days, …).
- **Thread:** a way for one program to do more than one thing at once (e.g., listen
  for commands while making sound).
```
