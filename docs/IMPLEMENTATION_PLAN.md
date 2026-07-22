# `clock` — Implementation Plan

How the project was built: the order of work, what each step delivered, and
*why* that order. Where [`README.md`](../README.md) is "what it does" and
[`DESIGN.md`](./DESIGN.md) is "why it's built this way," this document is the
**build roadmap** — the sequence and its rationale.

**Status:** ✅ Fully implemented. 13 modules, 79 tests, verified end-to-end.

---

## 1 — Context

Greenfield CLI alarm clock (no web UI, no database) with three headline
features chosen up front: a **client–daemon architecture**, **natural-language
scheduling**, and **fade-in + escalating wake actions**. The full rationale is
in [`DESIGN.md`](./DESIGN.md); this plan assumes those decisions and lays out how
to build them safely.

---

## 2 — Guiding principle: build bottom-up, test the pure core first

The single most important implementation choice was the **order of construction**:
build from the inside out.

- **Pure, dependency-free logic first** (data types, persistence, recurrence
  math, the parser). These have no threads, no sockets, no time, no audio — so
  they can be fully unit-tested the moment they're written.
- **I/O, concurrency, and process management last** (audio, scheduler loop,
  daemon, CLI). These are the hard-to-test parts, and by the time we reach them
  the logic they rely on is already proven correct.

Why this order wins over building top-down (CLI first) or feature-by-feature
(all of "alarms" then all of "timers"):

- **Every layer rests on tested ground.** When a bug appears in the daemon, you
  can trust the parser and scheduler beneath it are already correct — so you look
  in the right place.
- **The scary parts shrink.** By the time we wire up threads and sockets, most of
  the behavior is settled; the remaining risk is isolated to the plumbing.
- **Testability is designed in, not bolted on.** Building the pure core first
  forces clean seams (the injected clock, the `Player` interface) that make the
  outer layers testable too.

---

## 3 — Dependency layers (this dictates the order)

Each layer depends only on the ones below it, so they must be built bottom-to-top:

```
  ┌─────────────────────────────────────────────┐
  │  cli.py · render.py            (user-facing) │   Phase 7
  ├─────────────────────────────────────────────┤
  │  daemon.py                     (process)     │   Phase 6
  ├─────────────────────────────────────────────┤
  │  scheduler.py                  (timing loop) │   Phase 5
  ├─────────────────────────────────────────────┤
  │  audio.py · ringer.py          (sound)       │   Phase 4
  ├─────────────────────────────────────────────┤
  │  ipc.py                        (transport)   │   Phase 3
  ├─────────────────────────────────────────────┤
  │  nlp.py                        (parsing)     │   Phase 2
  ├─────────────────────────────────────────────┤
  │  repository.py · recurrence.py (engine)      │   Phase 1
  ├─────────────────────────────────────────────┤
  │  models.py · clock.py · config.py (core)     │   Phase 0
  └─────────────────────────────────────────────┘
```

---

## 4 — Phased build plan

| Phase | Deliverable | Depends on | Test checkpoint |
|---|---|---|---|
| 0 | Scaffold + core types | — | imports clean |
| 1 | Persistence + recurrence | 0 | `test_repository`, `test_recurrence` |
| 2 | Natural-language parser | 0 | `test_nlp` |
| 3 | IPC transport | — (self-contained) | `test_ipc` |
| 4 | Audio synthesis + ringer | 0 | `test_audio` + manual sound |
| 5 | Scheduler | 1, 4 | `test_scheduler` |
| 6 | Daemon | 1–5 | manual daemon lifecycle |
| 7 | CLI + rendering | 3, 6 | end-to-end |
| 8 | Docs + verification | all | full suite + live run |

### Phase 0 — Scaffold & core types
- **Goal:** a runnable package skeleton and the inert building blocks everything
  else references.
- **Files:** `pyproject.toml`, `src/clockcli/__init__.py`, `__main__.py`,
  `config.py` (XDG paths + tunables), `clock.py` (`SystemClock` / `FakeClock`),
  `models.py` (`Alarm`, `Timer`, `Recurrence`).
- **Delivers:** the injected-clock seam and the data model — the two things every
  later layer needs.
- **Why first:** nothing can be built or tested without the data types and the
  clock abstraction.

### Phase 1 — Persistence & recurrence
- **Goal:** save/load state safely, and compute an alarm's next fire time.
- **Files:** `repository.py` (atomic JSON store), `recurrence.py`
  (`next_occurrence` / `next_fire`).
- **Delivers:** durable storage and the core "when does this repeat?" math.
- **Test checkpoint:** round-trip persistence, no ID reuse, corrupt-file
  recovery, atomic-write cleanup; recurrence across week boundaries and the
  "don't re-fire the same instant" rule.

### Phase 2 — Natural-language parser
- **Goal:** turn phrases into structured alarms/durations.
- **Files:** `nlp.py` (`parse`, `parse_duration`).
- **Delivers:** the natural-language feature, as a pure function.
- **Test checkpoint:** a wide table of phrases → expected parse, plus clean
  rejection of nonsense. (This phase caught the `1h30m` regex bug.)

### Phase 3 — IPC transport
- **Goal:** the client↔daemon message channel.
- **Files:** `ipc.py` (`IpcServer`, `request`, framing helpers).
- **Delivers:** a self-contained, testable Unix-socket JSON protocol.
- **Why here:** independent of the domain logic, so it can be built and tested in
  isolation before the daemon needs it.
- **Test checkpoint:** in-process server+client round-trip; a crashing handler
  becomes a clean error reply.

### Phase 4 — Audio synthesis & ringer
- **Goal:** make sound with fade-in and escalation.
- **Files:** `audio.py` (PCM synthesis, backend detection, `Player` /
  `NullPlayer`, notify/TTS), `ringer.py` (ring state machine).
- **Delivers:** the fade-in + escalation feature, behind a `Player` interface so
  tests stay silent.
- **Test checkpoint:** pure functions (`render_pcm` length, rising fade-in,
  escalation stages) + a one-time manual check that real audio streams.

### Phase 5 — Scheduler
- **Goal:** decide when to fire and fire it.
- **Files:** `scheduler.py` (`tick()` decision logic + threaded `run()` loop).
- **Depends on:** persistence (what to schedule) and the ringer (what to trigger).
- **Delivers:** event-driven, interruptible scheduling with missed-alarm
  recovery.
- **Test checkpoint:** with `FakeClock` + a fake ringer — fires on time,
  recurring reschedules, one-shots are removed, missed alarm fires on resume,
  snooze reschedules, disabled alarms never fire.

### Phase 6 — Daemon
- **Goal:** the long-lived process that wires everything together.
- **Files:** `daemon.py` (spawn/detach, pid/socket lifecycle, signal handling,
  `_cmd_*` dispatch, `is_running`/`spawn_detached`/`stop_running`).
- **Delivers:** the running service and the full command surface.
- **Test checkpoint:** manual lifecycle — start, status, stop (waits for
  teardown), restart. (This phase caught the shutdown race.)

### Phase 7 — CLI & rendering
- **Goal:** the user-facing tool.
- **Files:** `cli.py` (Typer client, daemon auto-spawn), `render.py` (Rich tables,
  status panel, live timer countdown).
- **Delivers:** every command, with polished output.
- **Test checkpoint:** end-to-end from a real terminal.

### Phase 8 — Documentation & verification
- **Goal:** ship it with docs and prove it works as a whole.
- **Files:** `README.md`, `docs/DESIGN.md`, this plan, `.gitignore`.
- **Delivers:** install/usage docs, design rationale, and a green end-to-end run.

---

## 5 — Testing checkpoints (built in, not deferred)

Tests were written **alongside each phase**, not saved for the end. Two enablers
made this possible and are themselves deliverables of Phase 0/4:

- **`FakeClock`** (Phase 0) — removes real time, so scheduling is deterministic.
- **`NullPlayer`** (Phase 4) — removes real audio, so tests are silent.

Result: 79 tests running in ~3 seconds with no waiting and no noise. See
[`DESIGN.md` §9](./DESIGN.md#9--testing-strategy) for the coverage breakdown.

---

## 6 — Definition of done (acceptance criteria)

- [x] All unit tests pass (`pytest`), deterministically and silently.
- [x] `pip install -e .` succeeds; `clock` and `clockd` entry points work.
- [x] Alarms settable via natural language **and** explicit flags.
- [x] An alarm fires with an audible fade-in and escalates when ignored.
- [x] Snooze reschedules; dismiss stops; one-shots auto-delete; recurring persist.
- [x] Timers work, including the live `--watch` countdown.
- [x] The daemon survives closing the terminal (same PID across shells).
- [x] `daemon stop` shuts down cleanly and persists state.
- [x] Corrupt/missing store and missing audio backends degrade gracefully.

---

## 7 — Deferred (explicit non-goals for this build)

Tracked so they're visible rather than forgotten — details in
[`DESIGN.md` §10–11](./DESIGN.md#10--known-limitations--trade-offs):

- Automated tests for the ringer's threaded loop.
- Daylight-saving / timezone-aware scheduling.
- A message-size bound on the socket reader.
- A Windows port (loopback TCP transport behind `ipc.py`).
- Optional features: a dismissal challenge; pluggable custom wake actions.
```
