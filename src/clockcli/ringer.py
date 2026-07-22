"""The ring-state machine.

When the scheduler decides an alarm/timer should fire, it calls
:meth:`Ringer.start`.  The ringer owns a single background thread that streams
synthesized audio with a rising fade-in and escalates through wake actions
(desktop notification, then spoken announcement) the longer it is ignored.

Only one thing rings at a time — starting a new ring stops the current one.
``stop`` (dismiss) and the scheduler's snooze both simply stop the thread.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from . import audio
from .clock import Clock
from .config import Config

# How much audio to keep buffered ahead of the wall clock.  Small enough that
# fade-in/escalation track real time; large enough to avoid underruns.
_LEAD_SECONDS = 0.3
_CHUNK_SECONDS = 0.05


@dataclass
class RingInfo:
    kind: str          # "alarm" | "timer"
    ref_id: int
    title: str
    body: str
    started_at: str    # ISO, for status display


class Ringer:
    def __init__(self, config: Config, clock: Clock,
                 open_player=audio.open_player) -> None:
        self._cfg = config
        self._clock = clock
        self._open_player = open_player
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._info: RingInfo | None = None

    # ------------------------------------------------------------------ public
    def start(self, kind: str, ref_id: int, title: str, body: str) -> None:
        self.stop()  # never overlap two rings
        with self._lock:
            self._info = RingInfo(
                kind=kind, ref_id=ref_id, title=title, body=body,
                started_at=self._clock.now().isoformat(timespec="seconds"),
            )
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run, args=(title, body), name="ringer", daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        thread = self._thread
        self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        with self._lock:
            self._thread = None
            self._info = None

    def is_ringing(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    def current(self) -> RingInfo | None:
        return self._info

    # ------------------------------------------------------------------ thread
    def _run(self, title: str, body: str) -> None:
        cfg = self._cfg
        sr = cfg.sample_rate
        player = self._open_player(sr)
        start = self._clock.now()
        n = 0
        chunk = max(1, int(sr * _CHUNK_SECONDS))
        notified = spoke = False
        try:
            while not self._stop.is_set():
                elapsed = (self._clock.now() - start).total_seconds()
                if elapsed >= cfg.ring_max_seconds:
                    break

                # Escalation actions fire once as their thresholds are crossed.
                if (not notified and cfg.enable_notifications
                        and elapsed >= cfg.escalate_notify_seconds):
                    audio.notify(f"⏰ {title}", body or "Alarm")
                    notified = True
                if (not spoke and cfg.enable_speech
                        and elapsed >= cfg.escalate_speak_seconds):
                    audio.speak(_announcement(title, body))
                    spoke = True

                profile = audio.ring_profile(elapsed, cfg)
                pcm = audio.render_pcm(n, chunk, sr, profile)
                n += chunk
                if not player.write(pcm):
                    # Backend died or was absent: fall back to visual/spoken
                    # escalation and stop synthesizing silence into the void.
                    player.close()
                    player = audio.NullPlayer()
                    if not notified and cfg.enable_notifications:
                        audio.notify(f"⏰ {title}", body or "Alarm")
                        notified = True

                self._pace(n, sr, start)
        finally:
            player.close()

    def _pace(self, samples_generated: int, sample_rate: int, start) -> None:
        """Sleep so we stay ~``_LEAD_SECONDS`` ahead of real time.

        This makes fade-in/escalation track the wall clock regardless of how
        the audio backend buffers (or whether it's a NullPlayer).
        """
        audio_secs = samples_generated / sample_rate
        real_secs = (self._clock.now() - start).total_seconds()
        ahead = audio_secs - real_secs - _LEAD_SECONDS
        if ahead > 0:
            self._clock.sleep(min(ahead, 1.0))


def _announcement(title: str, body: str) -> str:
    label = body or title
    return f"Wake up. This is your alarm{': ' + label if label else ''}."
