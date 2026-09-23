"""``web/gates/serve.sh`` starts the server the gates measure, or nothing at all.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: tests/test_gates_serve_script.py
Deps:   pytest, web/gates/serve.sh
Tested: —

Key responsibilities:
- ``start`` refuses a port that already answers, instead of adopting whatever
  server is there.
- ``start`` fails as soon as its own uvicorn exits, rather than polling for 90 s
  or reporting a stranger's server as ready.
- The pid and log files are per-port, so two sessions on two ports do not read
  each other's state.

Design constraints:
- No uvicorn: the script resolves it from ``$VIRTUAL_ENV/bin/uvicorn`` first, so
  a stub there exercises the failure paths in under a second.
- Always an ephemeral port and a temporary ``AGNES_GATES_DATA_DIR``, so a real
  gate server running on this machine is untouched.
"""

from __future__ import annotations

import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SERVE = REPO / "web" / "gates" / "serve.sh"


class _Health(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 — BaseHTTPRequestHandler's own spelling
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def occupied_port():
    """A port held by a server that answers /api/health — someone else's Agnes, in effect."""
    server = HTTPServer(("127.0.0.1", 0), _Health)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def stub_venv(tmp_path) -> Path:
    """A virtualenv whose `uvicorn` exits immediately, like a real one whose bind failed."""
    binder = tmp_path / "venv" / "bin"
    binder.mkdir(parents=True)
    uvicorn = binder / "uvicorn"
    uvicorn.write_text("#!/bin/sh\necho 'ERROR: [Errno 48] Address already in use' >&2\nexit 1\n")
    uvicorn.chmod(0o755)
    return binder.parent


def run_start(port: int, tmp_path: Path, venv: Path | None = None) -> subprocess.CompletedProcess:
    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(tmp_path),
        "AGNES_GATES_PORT": str(port),
        "AGNES_GATES_DATA_DIR": str(tmp_path / "data"),
    }
    if venv is not None:
        env["VIRTUAL_ENV"] = str(venv)
    return subprocess.run(
        [str(SERVE), "start"], capture_output=True, text=True, timeout=120, env=env, cwd=str(REPO)
    )


def test_start_refuses_a_port_someone_else_is_serving(occupied_port, tmp_path) -> None:
    """Adopting the server that is already there is the worst outcome available.

    The gates would then measure a developer's own instance — its data, its switches, its
    session — and report green about a server this script never configured. Every other
    failure here is loud; this one is silent and wrong.
    """
    result = run_start(occupied_port, tmp_path)
    assert result.returncode != 0, (
        f"serve.sh start accepted a port that was already answering:\n{result.stdout}{result.stderr}"
    )
    combined = result.stdout + result.stderr
    assert "AGNES_GATES_PORT" in combined, combined
    assert "ready" not in result.stdout, result.stdout


def test_start_fails_as_soon_as_its_own_server_exits(free_port, tmp_path, stub_venv) -> None:
    """A uvicorn that died must not cost 90 s of polling before anyone hears about it."""
    started = time.monotonic()
    result = run_start(free_port, tmp_path, venv=stub_venv)
    elapsed = time.monotonic() - started
    assert result.returncode != 0, result.stdout
    assert elapsed < 60, f"took {elapsed:.0f}s to notice its own server had exited"
    combined = result.stdout + result.stderr
    assert "Address already in use" in combined, f"the server's own log is what says why:\n{combined}"


def test_pid_and_log_files_are_per_port(free_port, tmp_path, stub_venv) -> None:
    """Two sessions on two ports share one output directory; they must not share one pidfile.

    With a single pidfile the second session's `start` sees the first session's live pid,
    reports "already running", and leaves its own port with nothing on it.
    """
    out = REPO / "web" / "gates" / "output"
    # Asserted against what THIS run writes, not against the directory being clean: the
    # output directory is gitignored working state, and a checkout that ran the old
    # script still has its unsuffixed files lying there.
    before = {p.name: p.stat().st_mtime_ns for p in out.glob("uvicorn.*")} if out.exists() else {}
    run_start(free_port, tmp_path, venv=stub_venv)
    assert (out / f"uvicorn-{free_port}.log").exists(), sorted(p.name for p in out.glob("uvicorn*"))
    after = {p.name: p.stat().st_mtime_ns for p in out.glob("uvicorn.*")}
    assert after == before, (
        f"start wrote a path that does not name its port: {sorted(set(after) - set(before)) or sorted(after)}"
    )
