"""The wire protocol between the ``clock`` CLI (client) and the daemon (server).

Transport is a Unix domain socket; framing is newline-delimited JSON — one
request object per connection, one reply object back.  The format is
deliberately tiny and text-based so it is trivial to inspect (``socat`` /
``nc``) and to unit test in-process.

    request:  {"cmd": "add_alarm", "args": {...}}\\n
    reply:    {"ok": true, "data": {...}}\\n
              {"ok": false, "error": "message"}\\n
"""

from __future__ import annotations

import json
import os
import socket
import threading
from pathlib import Path
from typing import Callable

Handler = Callable[[dict], dict]

_RECV_CHUNK = 65536
_ACCEPT_TIMEOUT = 0.5  # lets the accept loop notice a stop request


class IpcError(Exception):
    """Raised on transport failure (daemon down, malformed frame, timeout)."""


# --------------------------------------------------------------------------- #
# Framing helpers
# --------------------------------------------------------------------------- #
def _send(conn: socket.socket, obj: dict) -> None:
    conn.sendall((json.dumps(obj) + "\n").encode("utf-8"))


def _recv_line(conn: socket.socket) -> str:
    buf = bytearray()
    while b"\n" not in buf:
        chunk = conn.recv(_RECV_CHUNK)
        if not chunk:
            break
        buf.extend(chunk)
    line = buf.split(b"\n", 1)[0]
    return line.decode("utf-8")


def ok(data=None) -> dict:
    return {"ok": True, "data": data}


def err(message: str) -> dict:
    return {"ok": False, "error": message}


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
def request(socket_path: Path | str, cmd: str, args: dict | None = None,
            timeout: float = 5.0) -> dict:
    """Send one request and return the parsed reply dict.

    Raises :class:`IpcError` if the daemon cannot be reached or replies with a
    malformed frame.
    """
    payload = {"cmd": cmd, "args": args or {}}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout)
            conn.connect(str(socket_path))
            _send(conn, payload)
            line = _recv_line(conn)
    except (ConnectionRefusedError, FileNotFoundError) as exc:
        raise IpcError("daemon not running") from exc
    except OSError as exc:
        raise IpcError(f"ipc error: {exc}") from exc

    if not line:
        raise IpcError("empty reply from daemon")
    try:
        return json.loads(line)
    except json.JSONDecodeError as exc:
        raise IpcError("malformed reply from daemon") from exc


def is_listening(socket_path: Path | str) -> bool:
    """Cheap liveness probe: can we connect to the socket?"""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(1.0)
            conn.connect(str(socket_path))
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# Server
# --------------------------------------------------------------------------- #
class IpcServer:
    """Accept-loop server that dispatches each request to ``handler``.

    Handler exceptions are caught and returned as ``{"ok": false, ...}`` so a
    bad command can never take the daemon down.
    """

    def __init__(self, socket_path: Path | str, handler: Handler) -> None:
        self.socket_path = Path(socket_path)
        self.handler = handler
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._running = threading.Event()

    def start(self) -> None:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        # Clear a stale socket left by an unclean shutdown.
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(str(self.socket_path))
        self._sock.listen(16)
        self._sock.settimeout(_ACCEPT_TIMEOUT)
        self._running.set()
        self._thread = threading.Thread(target=self._serve, name="ipc-server",
                                        daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        assert self._sock is not None
        while self._running.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                self._handle(conn)

    def _handle(self, conn: socket.socket) -> None:
        try:
            line = _recv_line(conn)
            req = json.loads(line)
            cmd = req.get("cmd", "")
            args = req.get("args", {})
            reply = self.handler({"cmd": cmd, "args": args})
        except json.JSONDecodeError:
            reply = err("malformed request")
        except Exception as exc:  # noqa: BLE001 - never crash the daemon
            reply = err(f"{type(exc).__name__}: {exc}")
        try:
            _send(conn, reply)
        except OSError:
            pass  # client hung up before reading the reply

    def stop(self) -> None:
        self._running.clear()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass
