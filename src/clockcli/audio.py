"""Sound output for the ringer.

The alarm tone is *synthesized in pure Python* (a soft repeating chime, 16-bit
signed mono PCM) and streamed to whichever system player is available.  This
means no bundled audio assets and — crucially for the fade-in feature — total
control over amplitude on a per-chunk basis.

Everything is behind small, swappable objects so tests can use :class:`NullPlayer`
and never touch the audio hardware:

    profile = ring_profile(elapsed, config)     # pure, testable
    pcm     = render_pcm(n, count, sr, ...)      # pure, testable
    player  = open_player(sr)                    # SubprocessPlayer or NullPlayer
"""

from __future__ import annotations

import array
import math
import shutil
import subprocess
from dataclasses import dataclass

from .config import Config

_MAX_I16 = 32767


# --------------------------------------------------------------------------- #
# Synthesis (pure functions)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class RingProfile:
    stage: int
    amplitude: float   # 0..1 master volume (this is what fades in)
    freq: float        # tone pitch in Hz
    beep_on: float     # seconds the tone sounds within each cycle
    beep_period: float # seconds per beep cycle (smaller = more urgent)


def ring_profile(elapsed: float, cfg: Config) -> RingProfile:
    """Map "seconds since the alarm started ringing" to a sound profile.

    Stage 0 fades in gently; stage 1 is full volume and faster; stage 2 is
    faster still and slightly higher pitched.  The escalation *actions*
    (notify/speak) are driven by the ringer using the same thresholds.
    """
    if elapsed < cfg.escalate_notify_seconds:
        ramp = elapsed / cfg.fade_in_seconds if cfg.fade_in_seconds > 0 else 1.0
        amplitude = _clamp(0.08 + 0.92 * ramp, 0.08, 1.0)
        return RingProfile(0, amplitude, cfg.tone_hz, 0.25, 0.90)
    if elapsed < cfg.escalate_speak_seconds:
        return RingProfile(1, 1.0, cfg.tone_hz, 0.15, 0.40)
    return RingProfile(2, 1.0, cfg.tone_hz * 1.12, 0.12, 0.28)


def render_pcm(n_start: int, count: int, sample_rate: int,
               profile: RingProfile) -> bytes:
    """Render ``count`` mono samples starting at absolute sample index ``n_start``.

    Sampling from an absolute index keeps phase continuous across chunks (no
    clicks at chunk boundaries).  A short attack/release envelope on each beep
    avoids clicks at the start/end of a tone too.
    """
    buf = array.array("h", bytes(2 * count))
    w = 2 * math.pi * profile.freq
    for i in range(count):
        t = (n_start + i) / sample_rate
        pos = t % profile.beep_period
        if pos < profile.beep_on:
            env = _beep_envelope(pos, profile.beep_on)
            sample = profile.amplitude * env * math.sin(w * t)
        else:
            sample = 0.0
        buf[i] = int(_clamp(sample, -1.0, 1.0) * _MAX_I16)
    return buf.tobytes()


def _beep_envelope(pos: float, beep_on: float) -> float:
    """Linear attack (5 ms) and release (25 ms) to keep beeps click-free."""
    attack, release = 0.005, 0.025
    if pos < attack:
        return pos / attack
    if pos > beep_on - release:
        return max(0.0, (beep_on - pos) / release)
    return 1.0


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


# --------------------------------------------------------------------------- #
# Players
# --------------------------------------------------------------------------- #
class Player:
    """Sink for raw s16le mono PCM."""

    def write(self, pcm: bytes) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError


class NullPlayer(Player):
    """Discards audio — used in tests and when no backend is available."""

    def write(self, pcm: bytes) -> bool:
        return True

    def close(self) -> None:
        pass


class SubprocessPlayer(Player):
    """Streams PCM to a system audio player over stdin."""

    def __init__(self, argv: list[str]) -> None:
        self._proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    def write(self, pcm: bytes) -> bool:
        if self._proc.stdin is None or self._proc.poll() is not None:
            return False
        try:
            self._proc.stdin.write(pcm)
            self._proc.stdin.flush()
            return True
        except (BrokenPipeError, OSError):
            return False

    def close(self) -> None:
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
        except OSError:
            pass
        try:
            self._proc.terminate()
            self._proc.wait(timeout=1.0)
        except Exception:  # noqa: BLE001
            self._proc.kill()


# Ordered by reliability of reading raw PCM from stdin on Linux/macOS.
def _backends(sample_rate: int) -> list[list[str]]:
    sr = str(sample_rate)
    return [
        ["paplay", "--raw", "--format=s16le", f"--rate={sr}", "--channels=1"],
        ["pw-play", "--format=s16", f"--rate={sr}", "--channels=1", "-"],
        ["aplay", "-q", "-f", "S16_LE", "-r", sr, "-c", "1", "-"],
        ["ffplay", "-hide_banner", "-loglevel", "error", "-nodisp", "-autoexit",
         "-f", "s16le", "-ar", sr, "-ch_layout", "mono", "-i", "-"],
        # macOS: afplay can't read raw stdin, but ffplay above covers it if
        # ffmpeg is installed; a dedicated backend can be added here later.
    ]


def open_player(sample_rate: int) -> Player:
    """Return the first available audio backend, or :class:`NullPlayer`."""
    for argv in _backends(sample_rate):
        if shutil.which(argv[0]):
            try:
                return SubprocessPlayer(argv)
            except OSError:
                continue
    return NullPlayer()


def available_backend() -> str | None:
    """Name of the audio backend that would be used (for diagnostics)."""
    for argv in _backends(44100):
        if shutil.which(argv[0]):
            return argv[0]
    return None


# --------------------------------------------------------------------------- #
# Escalation actions (best-effort, never raise)
# --------------------------------------------------------------------------- #
def notify(title: str, body: str) -> None:
    """Post a desktop notification via ``notify-send`` if present."""
    if not shutil.which("notify-send"):
        return
    try:
        subprocess.run(
            ["notify-send", "-u", "critical", "-a", "clock", title, body],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def speak(text: str) -> None:
    """Speak ``text`` via ``spd-say`` (Linux) or ``say`` (macOS) if present."""
    for tool, argv in (("spd-say", ["spd-say", "-w", text]),
                       ("say", ["say", text])):
        if shutil.which(tool):
            try:
                subprocess.run(
                    argv, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=15,
                )
            except (OSError, subprocess.SubprocessError):
                pass
            return
