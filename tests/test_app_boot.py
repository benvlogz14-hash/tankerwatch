"""app.py start-up: a port already taken must fail loudly (exit 2), not print a success URL and exit 0."""
from __future__ import annotations

import importlib.util
import socket
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("tw_app_main", Path(__file__).parents[1] / "app.py")
app_main = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app_main)  # type: ignore[union-attr]


@pytest.fixture
def held_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    try:
        yield sock.getsockname()[1]
    finally:
        sock.close()


def test_port_in_use_detects_a_listening_socket(held_port):
    assert app_main.port_in_use("127.0.0.1", held_port) is True
    free = socket.socket(); free.bind(("127.0.0.1", 0)); port = free.getsockname()[1]; free.close()
    assert app_main.port_in_use("127.0.0.1", port) is False


def test_port_is_free_right_after_a_copy_with_open_pages_was_closed():
    """The side that closes first leaves the connection in TIME_WAIT; that must not block a restart."""
    srv = socket.create_server(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    page = socket.create_connection(("127.0.0.1", port))
    conn, _ = srv.accept()
    conn.close()                    # the app goes first, with the page still open
    assert page.recv(1) == b""
    page.close()
    srv.close()
    assert app_main.port_in_use("127.0.0.1", port) is False


def test_main_returns_2_when_the_port_is_taken(held_port, monkeypatch, caplog):
    from tankerwatch.config import settings
    app_cfg = settings.data.setdefault("app", {})
    monkeypatch.setitem(app_cfg, "port", held_port)
    monkeypatch.setitem(app_cfg, "host", "127.0.0.1")
    with caplog.at_level("ERROR"):
        rc = app_main.main(["--headless"])
    assert rc == 2
    assert any("port in use?" in r.getMessage() for r in caplog.records)
