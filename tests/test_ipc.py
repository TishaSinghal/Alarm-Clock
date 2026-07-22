import pytest

from clockcli import ipc


@pytest.fixture
def server(tmp_path):
    """A running IpcServer with a small echo/dispatch handler."""
    sock = tmp_path / "t.sock"

    def handler(req):
        cmd = req["cmd"]
        if cmd == "echo":
            return ipc.ok(req["args"])
        if cmd == "boom":
            raise RuntimeError("kaboom")
        return ipc.err(f"unknown command: {cmd}")

    srv = ipc.IpcServer(sock, handler)
    srv.start()
    yield sock
    srv.stop()


def test_round_trip(server):
    reply = ipc.request(server, "echo", {"hello": "world", "n": 3})
    assert reply == {"ok": True, "data": {"hello": "world", "n": 3}}


def test_unknown_command(server):
    reply = ipc.request(server, "nope")
    assert reply["ok"] is False
    assert "unknown command" in reply["error"]


def test_handler_exception_becomes_error(server):
    reply = ipc.request(server, "boom")
    assert reply["ok"] is False
    assert "kaboom" in reply["error"]


def test_is_listening(server, tmp_path):
    assert ipc.is_listening(server) is True
    assert ipc.is_listening(tmp_path / "absent.sock") is False


def test_request_when_daemon_down(tmp_path):
    with pytest.raises(ipc.IpcError):
        ipc.request(tmp_path / "absent.sock", "echo")


def test_stop_removes_socket(tmp_path):
    sock = tmp_path / "s.sock"
    srv = ipc.IpcServer(sock, lambda req: ipc.ok())
    srv.start()
    assert sock.exists()
    srv.stop()
    assert not sock.exists()
