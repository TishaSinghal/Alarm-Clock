"""Configuration, defaults, and filesystem locations.

Follows the XDG Base Directory spec so state/config/runtime files live in the
conventional places.  All tunables (fade duration, snooze length, escalation
timings, tone) are overridable via an optional ``config.toml`` read with the
standard-library :mod:`tomllib`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path

APP_DIR_NAME = "clockcli"


# --------------------------------------------------------------------------- #
# Filesystem locations (XDG)
# --------------------------------------------------------------------------- #
def _xdg(env: str, default: Path) -> Path:
    value = os.environ.get(env)
    return Path(value) if value else default


def data_dir() -> Path:
    """Where persistent state (alarms/timers) lives."""
    base = _xdg("XDG_DATA_HOME", Path.home() / ".local" / "share")
    return base / APP_DIR_NAME


def config_dir() -> Path:
    base = _xdg("XDG_CONFIG_HOME", Path.home() / ".config")
    return base / APP_DIR_NAME


def runtime_dir() -> Path:
    """Where the socket + pid file live (short-lived, per-boot)."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        return Path(base) / APP_DIR_NAME
    # Fall back to state dir if the runtime dir is not provided (e.g. non-login
    # shells, cron).  Still per-user, just not tmpfs-backed.
    base_state = _xdg("XDG_STATE_HOME", Path.home() / ".local" / "state")
    return base_state / APP_DIR_NAME


def store_path() -> Path:
    return data_dir() / "alarms.json"


def socket_path() -> Path:
    return runtime_dir() / "clockd.sock"


def pid_path() -> Path:
    return runtime_dir() / "clockd.pid"


def log_path() -> Path:
    return data_dir() / "clockd.log"


def config_path() -> Path:
    return config_dir() / "config.toml"


def ensure_dirs() -> None:
    for d in (data_dir(), runtime_dir()):
        d.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- #
# Tunable settings
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Config:
    # Audio
    tone_hz: float = 660.0            # base pitch of the synthesized chime (E5)
    sample_rate: int = 44100
    fade_in_seconds: float = 8.0      # ramp from quiet to full over this window
    ring_max_seconds: float = 300.0   # auto-stop a neglected alarm after this

    # Snooze
    default_snooze_seconds: int = 540  # 9 minutes, the classic default

    # Escalation stage boundaries (seconds since the alarm started ringing).
    # Stage 0: gentle + fade-in.  Stage 1: full volume + desktop notification.
    # Stage 2: + spoken announcement.
    escalate_notify_seconds: float = 30.0
    escalate_speak_seconds: float = 60.0

    # Whether escalation may use desktop notifications / TTS at all.
    enable_notifications: bool = True
    enable_speech: bool = True

    def merged(self, overrides: dict) -> "Config":
        known = {f for f in self.__dataclass_fields__}  # type: ignore[attr-defined]
        clean = {k: v for k, v in overrides.items() if k in known}
        return replace(self, **clean)


def load_config() -> Config:
    """Load :class:`Config`, applying ``config.toml`` overrides if present."""
    cfg = Config()
    path = config_path()
    if not path.exists():
        return cfg
    try:
        import tomllib

        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except Exception:
        # A malformed config should never stop the alarm clock from working.
        return cfg
    section = data.get("clock", data)  # allow [clock] table or top-level keys
    if isinstance(section, dict):
        return cfg.merged(section)
    return cfg
