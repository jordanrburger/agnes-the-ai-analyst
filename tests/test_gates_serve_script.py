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
- The pid, log and data paths are per-port, so two sessions on two ports neither
  read each other's state nor delete each other's database.
- A server that is alive is not therefore ready: an unhealthy one is reported,
  never adopted, and one that never becomes healthy is not left running.

Design constraints:
- No uvicorn: the script resolves it from ``$VIRTUAL_ENV/bin/uvicorn`` first, so
  a stub there exercises the failure paths in under a second.
- Always an ephemeral port and a temporary ``AGNES_GATES_DATA_DIR``, so a real
  gate server running on this machine is untouched.
"""

from __future__ import annotations

import os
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


@pytest.fixture
def idle_venv(tmp_path) -> Path:
    """A virtualenv whose `uvicorn` stays alive forever without ever binding the port."""
    binder = tmp_path / "idle-venv" / "bin"
    binder.mkdir(parents=True)
    uvicorn = binder / "uvicorn"
    uvicorn.write_text('#!/bin/sh\necho $$ > "$AGNES_TEST_STUB_PIDFILE"\nexec sleep 120\n')
    uvicorn.chmod(0o755)
    return binder.parent


def run_start(
    port: int,
    tmp_path: Path,
    venv: Path | None = None,
    *,
    data_dir: bool = True,
    extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(tmp_path),
        "AGNES_GATES_PORT": str(port),
    }
    if data_dir:
        env["AGNES_GATES_DATA_DIR"] = str(tmp_path / "data")
    if extra:
        env.update(extra)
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


def test_each_port_gets_its_own_data_directory(free_port, tmp_path, stub_venv) -> None:
    """The per-port pidfile is worth nothing if the second session wipes the first one's database.

    ``start`` deletes its data directory to put both sides of a comparison in the same empty
    state. With one default path for every port that delete lands on a server that is still
    running — the documented two-session workflow, being destructive.
    """
    out = REPO / "web" / "gates" / "output"
    live = out / "data"
    live.mkdir(parents=True, exist_ok=True)
    sentinel = live / "another-sessions.duckdb"
    sentinel.write_text("in use")

    run_start(free_port, tmp_path, venv=stub_venv, data_dir=False)

    assert sentinel.exists(), "start deleted the data directory of a server running on another port"
    assert (out / f"data-{free_port}").is_dir(), sorted(p.name for p in out.glob("data*"))


def test_a_live_but_unhealthy_server_is_never_reported_as_ready(free_port, tmp_path) -> None:
    """`running` means a pid is alive, which is not the same as the gates having a server.

    A start that timed out, or a server wedged after binding, leaves exactly this state: the
    next `start` takes the short-circuit, prints "already running" and exits 0, and the gates
    then measure something that never answered /api/health.
    """
    idle = subprocess.Popen(["/bin/sh", "-c", "exec sleep 120"])
    out = REPO / "web" / "gates" / "output"
    out.mkdir(parents=True, exist_ok=True)
    pidfile = out / f"uvicorn-{free_port}.pid"
    pidfile.write_text(f"{idle.pid}\n")
    try:
        result = run_start(free_port, tmp_path)
        assert result.returncode != 0, f"reported a server that answers nothing as usable:\n{result.stdout}"
        assert "stop" in (result.stdout + result.stderr), result.stdout + result.stderr
    finally:
        idle.kill()
        idle.wait()
        pidfile.unlink(missing_ok=True)


def test_a_server_that_never_becomes_healthy_is_not_left_running(free_port, tmp_path, idle_venv) -> None:
    """Timing out and walking away is what creates the live-but-unhealthy state above."""
    stub_pidfile = tmp_path / "stub.pid"
    result = run_start(
        free_port,
        tmp_path,
        venv=idle_venv,
        extra={"AGNES_TEST_STUB_PIDFILE": str(stub_pidfile), "AGNES_GATES_READY_TIMEOUT": "3"},
    )
    assert result.returncode != 0, result.stdout
    pid = int(stub_pidfile.read_text().strip())
    time.sleep(0.5)
    with pytest.raises(OSError):
        os.kill(pid, 0)  # reaped, not orphaned
    assert not (REPO / "web" / "gates" / "output" / f"uvicorn-{free_port}.pid").exists()
