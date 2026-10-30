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
- A live pid and a healthy port are two facts about possibly two different
  processes; ``start`` reports a server only when they are about the same one.
- Every health probe is bounded, so a listener that never answers fails the
  command instead of hanging it past any timeout.
- ``stop`` signals only a process it can identify as its own uvicorn: a pidfile
  outlives the process it names, and pid numbers are reused.
- ``stop`` returns only once that process is gone, so the ``start`` that follows
  does not meet the server it just stopped still holding the port — and a server
  that ignores SIGTERM is killed rather than waited on forever, with a failure
  reported rather than "stopped" when not even SIGKILL freed the port.
- ``start`` giving up on a server that never became healthy owes the same
  promise ``stop`` does: the process is gone, and the pidfile outlives it only
  until it is.
- The server runs unauthenticated, so where its state lives is pinned to the
  disposable directory this script made, never inherited from the caller.
- Two concurrent ``start`` calls on one port do not both reach the wipe: the
  checks are reservations, not observations, so the second is refused with the
  first session's data directory still whole.
- A lock is taken in two steps — the lock itself, then the line naming its
  holder — and one seen between them is held all the same: the refusal comes
  from the kernel, and the wait buys only the pid the caller is told to wait for.
- A lock whose holder is gone is not a lock: the kernel released it when that
  process ended, so a start killed mid-sequence blocks nothing that follows it.
- Several starts recovering one abandoned lock at the same instant produce
  exactly one winner; the rest are refused, not admitted alongside it.
- Two ports pointed at ONE ``AGNES_GATES_DATA_DIR`` are serialized on that
  directory, so a start that has stamped it but not yet launched its server —
  invisible to every check that looks for a running process — still keeps it.
- The recursive delete is reachable only for this script's own data directory,
  and the port it is named after has to be a number.
- A relative ``AGNES_GATES_DATA_DIR`` names ONE directory: the one that gets
  wiped is the one the server is handed, even though the two are read from
  different working directories.

Design constraints:
- No uvicorn: the script resolves it from ``$VIRTUAL_ENV/bin/uvicorn`` first, so
  a stub there exercises the failure paths in under a second.
- Always an ephemeral port and a temporary ``AGNES_GATES_DATA_DIR``, so a real
  gate server running on this machine is untouched.
"""

from __future__ import annotations

import os
import sys
import shlex
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SERVE = REPO / "web" / "gates" / "serve.sh"
# Same lookup the script gets: `run_start` hands it a fixed PATH, so a machine without lsof
# there is one where serve.sh cannot tell who owns a port and the test has nothing to assert.
LSOF = next((p for p in ("/usr/bin/lsof", "/usr/sbin/lsof", "/bin/lsof") if Path(p).exists()), None)


class _Health(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # BaseHTTPRequestHandler's own spelling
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


class _Stall(BaseHTTPRequestHandler):
    """Accepts the request and never answers it — an HTTP listener, not a working server."""

    release = threading.Event()

    def do_GET(self) -> None:  # BaseHTTPRequestHandler's own spelling
        self.release.wait(120)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def stalled_port():
    """A port held by a server that accepts /api/health and then goes quiet."""
    _Stall.release.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Stall)
    server.daemon_threads = True  # a blocked handler must not hold the interpreter at exit
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        _Stall.release.set()
        server.shutdown()
        server.server_close()


@pytest.fixture
def live_pid():
    """A process that is alive and serves nothing: what a wedged or dispossessed server looks like."""
    proc = subprocess.Popen(["/bin/sh", "-c", "exec sleep 120"])
    try:
        yield proc.pid
    finally:
        proc.kill()
        proc.wait()


@pytest.fixture
def ours_pid(tmp_path):
    """A live process `is_ours` accepts: a gate server wedged, or one that has lost its port.

    `live_pid` is alive and nothing else, which since `start` learned to ask `is_ours` is a
    stale pidfile rather than a server — a different case, with its own test.
    """
    spawned: list[int] = []

    def spawn(port: int) -> int:
        pid = _uvicorn_lookalike(port, "slow", tmp_path / f"ready-{port}")
        spawned.append(pid)
        return pid

    yield spawn
    for pid in spawned:
        _reap(pid)


@pytest.fixture
def planted_pidfile():
    """Write a pid into the per-port pidfile, the way an earlier `start` would have left it."""
    written: list[Path] = []

    def plant(port: int, pid: int) -> Path:
        out = REPO / "web" / "gates" / "output"
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"uvicorn-{port}.pid"
        path.write_text(f"{pid}\n")
        written.append(path)
        return path

    yield plant
    for path in written:
        path.unlink(missing_ok=True)


@pytest.fixture
def planted_lock():
    """Leave the per-port start lock behind the way a `start` killed mid-sequence does.

    The file and the pid in it are all that survives such a start: the lock itself was the
    kernel's, and it went when the process did. So this is an ABANDONED lock, not a held one —
    for a held one, see `held_lock`, which needs a live process because nothing else can hold
    an flock.
    """
    planted: list[Path] = []

    def plant(port: int, pid: int) -> Path:
        out = REPO / "web" / "gates" / "output"
        out.mkdir(parents=True, exist_ok=True)
        lock = out / f"start-{port}.lock"
        lock.write_text(f"{pid}\n")
        planted.append(lock)
        return lock

    yield plant
    for lock in planted:
        lock.unlink(missing_ok=True)


@pytest.fixture
def held_lock():
    """Hold a lock file the way a `start` in flight holds it: flocked first, named second.

    `delay` reproduces the gap between those two steps, which is the window a contender can
    land in — the lock is held, and the file does not say by whom yet.
    """
    procs: list[subprocess.Popen] = []
    paths: list[Path] = []

    def hold(path: Path, delay: float = 0.0) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        code = (
            "import fcntl, os, sys, time\n"
            "path, delay = sys.argv[1], float(sys.argv[2])\n"
            "fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)\n"
            "fcntl.flock(fd, fcntl.LOCK_EX)\n"
            "sys.stdout.write('locked\\n')\n"
            "sys.stdout.flush()\n"
            "time.sleep(delay)\n"
            "open(path, 'w').write(f'{os.getpid()}\\n')\n"
            "time.sleep(300)\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", code, str(path), str(delay)],
            stdout=subprocess.PIPE,
            text=True,
        )
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "locked", "the holder never took the lock"
        procs.append(proc)
        paths.append(path)
        return proc.pid

    yield hold
    for proc in procs:
        proc.kill()
        proc.wait()
    for path in paths:
        path.unlink(missing_ok=True)


@pytest.fixture
def dead_pid() -> int:
    """A pid number nothing holds: what a `start` killed mid-sequence leaves in its lock."""
    proc = subprocess.Popen(["/bin/sh", "-c", "exit 0"])
    proc.wait()
    return proc.pid


@pytest.fixture
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


STUB_DATABASE_URL = "postgresql+psycopg://gates@127.0.0.1:5432/"


def with_stub_python(binder: Path) -> Path:
    """`start` runs its Postgres steps with the venv's own `python`; this one answers each with a URL."""
    python = binder / "python"
    python.write_text(
        '#!/bin/sh\n[ "$1" = "-" ] || exit 0\ncat >/dev/null\necho "%s${3:-postgres}"\n' % STUB_DATABASE_URL
    )
    python.chmod(0o755)
    return binder.parent


@pytest.fixture
def stub_venv(tmp_path) -> Path:
    """A virtualenv whose `uvicorn` exits immediately, like a real one whose bind failed."""
    binder = tmp_path / "venv" / "bin"
    binder.mkdir(parents=True)
    uvicorn = binder / "uvicorn"
    uvicorn.write_text("#!/bin/sh\necho 'ERROR: [Errno 48] Address already in use' >&2\nexit 1\n")
    uvicorn.chmod(0o755)
    return with_stub_python(binder)


@pytest.fixture
def idle_venv(tmp_path) -> Path:
    """A virtualenv whose `uvicorn` stays alive forever without ever binding the port."""
    binder = tmp_path / "idle-venv" / "bin"
    binder.mkdir(parents=True)
    uvicorn = binder / "uvicorn"
    uvicorn.write_text('#!/bin/sh\necho $$ > "$0.pid"\nexec sleep 120\n')
    uvicorn.chmod(0o755)
    return with_stub_python(binder)


@pytest.fixture
def slow_venv(tmp_path) -> Path:
    """A stub uvicorn that holds the start open a few seconds before failing to bind.

    A lock is only interesting while somebody holds it: `stub_venv` exits so fast that a
    contender arriving a moment later finds the lock free and takes it legitimately, which
    would prove nothing about two of them arriving at once.
    """
    binder = tmp_path / "slow-venv" / "bin"
    binder.mkdir(parents=True)
    uvicorn = binder / "uvicorn"
    uvicorn.write_text("#!/bin/sh\nsleep 6\necho 'ERROR: [Errno 48] Address already in use' >&2\nexit 1\n")
    uvicorn.chmod(0o755)
    return with_stub_python(binder)


@pytest.fixture
def recording_venv(tmp_path) -> Path:
    """A stub uvicorn that records the DATA_DIR it was handed, and where it was standing.

    A relative DATA_DIR means nothing on its own — only the directory it resolves against
    makes it a location — so the stub reports both and the test resolves them the way the
    server would.
    """
    binder = tmp_path / "recording-venv" / "bin"
    binder.mkdir(parents=True)
    uvicorn = binder / "uvicorn"
    uvicorn.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n%s\\n" "$PWD" "$DATA_DIR" >"$0.record"\n'
        "echo 'ERROR: [Errno 48] Address already in use' >&2\n"
        "exit 1\n"
    )
    uvicorn.chmod(0o755)
    return with_stub_python(binder)


def run_start(
    port: int | str,
    tmp_path: Path,
    venv: Path | None = None,
    *,
    data_dir: bool = True,
    extra: dict[str, str] | None = None,
    cwd: Path | None = None,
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
        [str(SERVE), "start"],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        cwd=str(cwd or REPO),
        check=False,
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


def test_a_live_but_unhealthy_server_is_never_reported_as_ready(free_port, tmp_path, ours_pid, planted_pidfile) -> None:
    """`running` means a pid is alive, which is not the same as the gates having a server.

    A start that timed out, or a server wedged after binding, leaves exactly this state: the
    next `start` takes the short-circuit, prints "already running" and exits 0, and the gates
    then measure something that never answered /api/health.
    """
    planted_pidfile(free_port, ours_pid(free_port))
    result = run_start(free_port, tmp_path)
    assert result.returncode != 0, f"reported a server that answers nothing as usable:\n{result.stdout}"
    assert "stop" in (result.stdout + result.stderr), result.stdout + result.stderr


def test_a_pidfile_whose_number_was_recycled_does_not_wedge_start(
    free_port, tmp_path, live_pid, planted_pidfile, stub_venv
) -> None:
    """A server that crashed leaves its pidfile, and the OS hands its number to someone else.

    `kill -0` then reports that pidfile alive while the port is free and nothing is serving the
    gates, and the unhealthy-server branch above fires on every later `start` — pointing at a
    `stop` the caller has no reason to suspect they need. `stop` itself has always told the two
    apart by asking `is_ours`; `start` asks it too, so a recycled number is cleared, not obeyed.
    """
    planted_pidfile(free_port, live_pid)
    result = run_start(free_port, tmp_path, venv=stub_venv)
    combined = result.stdout + result.stderr
    assert "stale" in combined, f"the stale pidfile was treated as a running server:\n{combined}"
    assert "Address already in use" in combined, (
        f"start refused instead of reaching its own uvicorn:\n{combined}"
    )


@pytest.mark.skipif(LSOF is None, reason="without lsof the script cannot tell which process owns the port")
def test_start_refuses_a_port_its_own_pid_does_not_own(occupied_port, tmp_path, ours_pid, planted_pidfile) -> None:
    """A live pid and a healthy port are two facts, and they can be about two different processes.

    `running` asks only whether the recorded pid still exists; `healthy` asks only whether SOME
    server answers the port. A gate server that is alive but has lost its port, next to a
    developer's own instance that took it, satisfies both — and the short-circuit then hands the
    gates that instance to measure while reporting our own pid as the server.
    """
    our_pid = ours_pid(occupied_port)
    planted_pidfile(occupied_port, our_pid)
    result = run_start(occupied_port, tmp_path)
    assert result.returncode != 0, f"adopted a server that merely answers the port:\n{result.stdout}{result.stderr}"
    combined = result.stdout + result.stderr
    assert str(our_pid) in combined, f"the refusal must name the pid it was told to trust:\n{combined}"


def test_a_stalled_health_endpoint_cannot_hang_start(stalled_port, tmp_path, ours_pid, planted_pidfile) -> None:
    """The timeout counts iterations of a loop whose probe has no deadline of its own.

    A listener that accepts the connection and never answers blocks curl indefinitely, so neither
    the readiness timeout nor the cleanup it guards can ever be reached: `start` hangs rather than
    failing, which is the one outcome a gate runner cannot recover from on its own.
    """
    planted_pidfile(stalled_port, ours_pid(stalled_port))
    started = time.monotonic()
    result = run_start(stalled_port, tmp_path, extra={"AGNES_GATES_READY_TIMEOUT": "3"})
    elapsed = time.monotonic() - started
    assert result.returncode != 0, result.stdout
    assert elapsed < 60, f"the health probe blocked for {elapsed:.0f}s with no deadline"


def test_a_server_that_never_becomes_healthy_is_not_left_running(free_port, tmp_path, idle_venv) -> None:
    """Timing out and walking away is what creates the live-but-unhealthy state above."""
    stub_pidfile = idle_venv / "bin" / "uvicorn.pid"
    result = run_start(
        free_port,
        tmp_path,
        venv=idle_venv,
        extra={"AGNES_GATES_READY_TIMEOUT": "3"},
    )
    assert result.returncode != 0, result.stdout
    pid = int(stub_pidfile.read_text().strip())
    with pytest.raises(OSError):
        os.kill(pid, 0)  # reaped, not orphaned
    assert not (REPO / "web" / "gates" / "output" / f"uvicorn-{free_port}.pid").exists()


def run_serve(
    command: str, port: int, tmp_path: Path, extra: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(tmp_path),
        "AGNES_GATES_PORT": str(port),
        "AGNES_GATES_DATA_DIR": str(tmp_path / "data"),
        **(extra or {}),
    }
    return subprocess.run(
        [str(SERVE), command], capture_output=True, text=True, timeout=60, env=env, cwd=str(REPO), check=False
    )


def test_stop_never_signals_a_pid_it_did_not_start(free_port, tmp_path, live_pid, planted_pidfile) -> None:
    """A pid number outlives the process that held it, and the next owner is a stranger.

    A gates server that exits without running `stop` leaves its pidfile behind. Pid numbers wrap,
    so that number is eventually handed to an unrelated process on the developer's machine — and
    `stop`, which CI runs unconditionally in cleanup, would then kill it. Liveness is not identity:
    the only evidence that a pid is ours is that it is running our uvicorn on our port.
    """
    pidfile = planted_pidfile(free_port, live_pid)

    result = run_serve("stop", free_port, tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    os.kill(live_pid, 0)  # raises ProcessLookupError if `stop` killed the stranger
    assert not pidfile.exists(), "a stale pidfile must still be cleaned up, or `start` stays blocked"
    assert "stopped" not in result.stdout, result.stdout
    assert "stale" in (result.stdout + result.stderr), result.stdout + result.stderr


def test_start_refuses_a_port_that_is_not_a_number(tmp_path) -> None:
    """The port is a path fragment as much as it is a port.

    It names the pidfile, the log and the data directory ``start`` deletes, so a value that
    is not a number has to stop the run before anything is built out of it — there is no
    reading of ``$OUT/data-$PORT`` under which a non-numeric ``$PORT`` is the directory this
    script meant to recurse into.
    """
    result = run_start("8000/../../..", tmp_path)
    assert result.returncode != 0, f"serve.sh accepted a non-numeric port:\n{result.stdout}{result.stderr}"
    combined = result.stdout + result.stderr
    assert "AGNES_GATES_PORT" in combined, combined
    assert "ready" not in result.stdout, result.stdout


def test_start_never_deletes_a_data_directory_it_did_not_create(free_port, tmp_path, stub_venv) -> None:
    """``AGNES_GATES_DATA_DIR`` moves the server's state; it must not move the ``rm -rf``.

    ``start`` wipes its data directory on every run. The variable exists so a session can put
    that state somewhere else, and the paths a mistake reaches for — a home directory, a real
    ``DATA_DIR``, a typo — are exactly the ones whose contents nobody wants deleted. A
    directory this script did not create is one it refuses to empty.
    """
    theirs = tmp_path / "somebody-elses-state"
    theirs.mkdir()
    sentinel = theirs / "real.duckdb"
    sentinel.write_text("not the gates'")

    result = run_start(free_port, tmp_path, venv=stub_venv, data_dir=False, extra={"AGNES_GATES_DATA_DIR": str(theirs)})

    assert sentinel.exists(), "start deleted a data directory it had never created"
    assert result.returncode != 0, result.stdout
    assert "AGNES_GATES_DATA_DIR" in result.stdout + result.stderr, result.stderr


def test_start_refuses_a_directory_whose_marker_is_not_its_own_stamp(free_port, tmp_path, stub_venv) -> None:
    """The marker is evidence, and evidence that says nothing protects nothing.

    ``start`` reaches ``rm -rf`` on any directory carrying a file of the marker's name, whatever
    is inside it — so a stale, truncated or coincidental one buys the same deletion as a real
    stamp. What this script actually writes there is the port of the run that created the
    directory; a marker holding anything else is not proof it ever ran here, and the contents
    have to survive.
    """
    theirs = tmp_path / "somebody-elses-state"
    theirs.mkdir()
    (theirs / ".agnes-gate-data").write_text("whatever was here before")
    sentinel = theirs / "real.duckdb"
    sentinel.write_text("not the gates'")

    result = run_start(free_port, tmp_path, venv=stub_venv, data_dir=False, extra={"AGNES_GATES_DATA_DIR": str(theirs)})

    assert sentinel.exists(), "start deleted a directory whose marker was not its own stamp"
    assert result.returncode != 0, result.stdout
    assert "AGNES_GATES_DATA_DIR" in result.stdout + result.stderr, result.stderr


def test_a_directory_start_created_is_reset_without_complaint(free_port, tmp_path, stub_venv) -> None:
    """The guard is about provenance, not about being empty: its own directory stays reusable."""
    ours = tmp_path / "gate-state"
    run_start(free_port, tmp_path, venv=stub_venv, data_dir=False, extra={"AGNES_GATES_DATA_DIR": str(ours)})
    assert (ours / ".agnes-gate-data").exists(), sorted(p.name for p in ours.iterdir())
    leftover = ours / "system.duckdb"
    leftover.write_text("from the last run")

    result = run_start(free_port, tmp_path, venv=stub_venv, data_dir=False, extra={"AGNES_GATES_DATA_DIR": str(ours)})

    assert not leftover.exists(), "start left the previous run's state in place"
    assert "AGNES_GATES_DATA_DIR" not in result.stderr, f"refused its own directory:\n{result.stderr}"


def test_a_second_start_on_one_port_cannot_wipe_the_first_ones_data(
    free_port, tmp_path, held_lock
) -> None:
    """``running`` and ``port_busy`` are checks, not reservations.

    Two ``start`` calls on one port can both pass them — neither server is up yet — and both
    then reach the wipe, each deleting the directory the other is filling. The second one has
    to be refused while the first one's data is still whole, which is only true if the port is
    reserved across the whole sequence rather than merely observed at the top of it.
    """
    holder = held_lock(REPO / "web" / "gates" / "output" / f"start-{free_port}.lock")
    data = tmp_path / "data"
    data.mkdir()
    (data / ".agnes-gate-data").touch()
    sentinel = data / "system.duckdb"
    sentinel.write_text("the first start is still writing this")

    result = run_start(free_port, tmp_path)

    assert sentinel.exists(), "a concurrent start wiped the data directory of the start already in flight"
    assert result.returncode != 0, result.stdout
    assert str(holder) in result.stdout + result.stderr, "the refusal must name who holds the port"


def test_a_start_lock_left_by_a_dead_process_is_taken_over(
    free_port, tmp_path, stub_venv, dead_pid, planted_lock
) -> None:
    """A lock is a reservation for the length of a start, not a tombstone.

    A ``start`` killed between taking the lock and releasing it leaves the directory behind;
    if that counted as held, the port could never be started again without a hand-deleted
    lock — a worse failure than the race the lock exists to prevent.
    """
    planted_lock(free_port, dead_pid)

    result = run_start(free_port, tmp_path, venv=stub_venv)

    combined = result.stdout + result.stderr
    assert "already starting" not in combined, f"refused on a lock nobody holds:\n{combined}"
    assert "Address already in use" in combined, f"the start never got as far as its own uvicorn:\n{combined}"


def test_a_relative_data_dir_names_one_directory_not_two(free_port, tmp_path, recording_venv) -> None:
    """The directory `start` wipes must be the directory the server then writes to.

    `AGNES_GATES_DATA_DIR` is read from two working directories: `reset_data` runs in the
    caller's, while the uvicorn subshell `cd`s to the repository root before passing it on as
    `DATA_DIR`. A relative value therefore used to resolve to two different places — `start`
    would wipe and stamp one while the server wrote to the other, so the state that is supposed
    to be empty on every run accumulated instead, and the marker guard protected a directory
    nothing was using.
    """
    record = recording_venv / "bin" / "uvicorn.record"
    run_start(
        free_port,
        tmp_path,
        venv=recording_venv,
        data_dir=False,
        cwd=tmp_path,
        extra={"AGNES_GATES_DATA_DIR": "gate-data"},
    )

    assert record.exists(), "the stub uvicorn never ran, so the script never got as far as handing it a DATA_DIR"
    server_cwd, server_data = record.read_text().splitlines()
    served = Path(server_cwd, server_data).resolve()
    wiped = (tmp_path / "gate-data").resolve()

    assert (wiped / ".agnes-gate-data").exists(), (
        f"`start` did not initialize {wiped}, the directory a relative override names from {tmp_path}"
    )
    assert served == wiped, (
        f"`start` prepared {wiped} but handed the server {served} — a relative "
        "AGNES_GATES_DATA_DIR resolved against two different working directories"
    )


def test_a_lock_with_no_owner_yet_is_waited_on_rather_than_stolen(
    free_port, tmp_path, held_lock
) -> None:
    """A lock and the line naming its holder are written one after the other, not at once.

    A contender that looks in that gap finds a lock file with nothing in it. Under the
    directory protocol this replaced, that was a correctness hole — an ownerless lock looked
    abandoned, and taking it over put both starts on the same port. The kernel now answers
    first, so the refusal is never in doubt; what the wait still buys is the one thing a
    refusal owes its caller, which pid to wait for.
    """
    lock = REPO / "web" / "gates" / "output" / f"start-{free_port}.lock"
    data = tmp_path / "data"
    data.mkdir()
    (data / ".agnes-gate-data").write_text(f"{free_port}\n")
    sentinel = data / "system.duckdb"
    sentinel.write_text("the start that took the lock is still writing this")

    # Locked now, named two seconds from now: long enough that a contender which refuses on
    # sight would have nothing to name, short enough to land inside the grace it counts through.
    holder = held_lock(lock, delay=2)
    result = run_start(free_port, tmp_path, extra={"AGNES_GATES_LOCK_GRACE": "20"})

    assert sentinel.exists(), "a lock seen mid-acquire was taken over, and the wipe followed"
    assert result.returncode != 0, result.stdout
    combined = result.stdout + result.stderr
    assert str(holder) in combined, f"the refusal must name who holds the port:\n{combined}"


def test_a_start_in_flight_on_another_port_keeps_its_data_directory(
    free_port, tmp_path, held_lock
) -> None:
    """The marker says which port owns the directory; it does not say when that port is ready.

    A start stamps the marker and only then launches uvicorn, so between the two it owns the
    directory invisibly — no pidfile, no process for ``other_port_running`` to find. A second
    port pointed at the same ``AGNES_GATES_DATA_DIR`` would read "owned by a server that is
    not running" and delete a half-built state. The two are serialized on the directory
    itself, which is the only thing both of them can see.
    """
    data = tmp_path / "data"
    data.mkdir()
    (data / ".agnes-gate-data").write_text("8123\n")
    sentinel = data / "system.duckdb"
    sentinel.write_text("port 8123 is still initializing this")
    holder = held_lock(tmp_path / "data.lock")

    result = run_start(free_port, tmp_path)

    assert sentinel.exists(), "a start still in flight on another port lost its data directory"
    assert result.returncode != 0, result.stdout
    combined = result.stdout + result.stderr
    assert str(holder) in combined, f"the refusal must name who holds the directory:\n{combined}"


def _uvicorn_lookalike(port: int, on_term: str, ready: Path) -> int:
    """Start a process `is_ours` accepts — `app.main:app --port <port>` in its command line.

    Detached through a shell that exits immediately, so it is nobody's child: a real gates server
    is `nohup`ed and reparented, and a process still owned by this test would linger as a zombie
    that every `kill -0` — the script's own included — reports as alive. `on_term` decides how it
    answers SIGTERM: a server shutting down takes a moment, and a wedged one never answers at all.

    Returning the pid is not enough to hand back: an interpreter that has not yet run
    `signal.signal` still has the default disposition, so a `stop` that arrived in that window
    killed the process SIGTERM was supposed to be ignored by, and the test saw a clean "stopped"
    instead of the kill it was asserting on. The child touches `ready` once its handler is
    installed, and this waits for that file before any signal can be sent.
    """
    code = {
        "slow": "import signal,sys,time;"
        "signal.signal(signal.SIGTERM, lambda *a: (time.sleep(3), sys.exit(0)));"
        f"open({str(ready)!r}, 'w').close();"
        "time.sleep(120)",
        "never": "import signal,time;"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN);"
        f"open({str(ready)!r}, 'w').close();"
        "time.sleep(120)",
    }[on_term]
    argv = " ".join(
        shlex.quote(part) for part in (sys.executable, "-c", code, "app.main:app", "--port", str(port))
    )
    spawned = subprocess.run(
        # The background process must not inherit the pipe: reading to EOF would then wait for
        # the lookalike itself, not for the shell that spawned it.
        ["/bin/sh", "-c", f"{argv} >/dev/null 2>&1 </dev/null & echo $!"],
        capture_output=True,
        text=True,
        check=True,
    )
    pid = int(spawned.stdout.strip())
    deadline = time.monotonic() + 15
    while not ready.exists():
        if time.monotonic() > deadline:
            _reap(pid)
            raise AssertionError(f"lookalike pid {pid} never installed its SIGTERM handler")
        time.sleep(0.02)
    return pid


def test_stop_returns_only_once_the_port_is_free(free_port, tmp_path, planted_pidfile) -> None:
    """The word "stopped" has to describe what the next command finds, not what the signal asked for.

    `kill` returns as soon as the signal is delivered; uvicorn keeps its listening socket until it
    has finished shutting down. `stop` printed "stopped" into that window, so the obvious next
    command — `start`, in CI's cleanup-then-restart and in every local retry — probed the port,
    found the server it had just stopped still listening, and refused it as someone else's:
    "port 8100 already has something listening on it". Accurate, and useless.
    """
    pid = _uvicorn_lookalike(free_port, "slow", tmp_path / "lookalike-ready")
    planted_pidfile(free_port, pid)
    try:
        result = run_serve("stop", free_port, tmp_path)

        assert result.returncode == 0, result.stdout + result.stderr
        assert "stopped" in result.stdout, result.stdout + result.stderr
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)  # alive here means `stop` returned into the window it created
    finally:
        _reap(pid)


def test_a_server_that_ignores_sigterm_does_not_keep_the_port(free_port, tmp_path, planted_pidfile) -> None:
    """Waiting for a wedged server forever would leave the port occupied, which is the thing `stop` is for."""
    pid = _uvicorn_lookalike(free_port, "never", tmp_path / "lookalike-ready")
    planted_pidfile(free_port, pid)
    try:
        result = run_serve("stop", free_port, tmp_path, extra={"AGNES_GATES_STOP_TIMEOUT": "2"})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "ignored SIGTERM" in result.stderr, result.stdout + result.stderr
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    finally:
        _reap(pid)


def _reap(pid: int) -> None:
    """Make sure a detached lookalike cannot outlive the test that started it."""
    try:
        os.kill(pid, 9)
    except ProcessLookupError:
        pass


def test_several_starts_recovering_one_abandoned_lock_produce_one_winner(
    free_port, tmp_path, slow_venv, planted_lock, dead_pid
) -> None:
    """Recovery has to be exclusive too, or the race comes back by way of the recovery path.

    One contender finding an abandoned lock and taking it is the easy half. The half that
    used to be wrong is several arriving at once: the protocol this replaced recovered by
    burying the corpse under a second lock of its own, and two starts that both found THAT
    one abandoned could each delete what the other had just created — after which both held
    the port and both wiped the data directory the other was filling.

    An `flock` cannot be observed between its halves and leaves nothing behind to reclaim, so
    the abandoned file here is just a file: exactly one of these starts gets past it and
    reaches its own uvicorn (which reports the port busy), and the rest are refused.
    """
    planted_lock(free_port, dead_pid)
    contenders = 4
    ready = threading.Barrier(contenders)
    results: list[subprocess.CompletedProcess] = []

    def contend() -> None:
        ready.wait()
        results.append(run_start(free_port, tmp_path, venv=slow_venv))

    threads = [threading.Thread(target=contend) for _ in range(contenders)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)

    assert len(results) == contenders, "a contender never returned"
    through = [r for r in results if "Address already in use" in r.stdout + r.stderr]
    refused = [r for r in results if "already starting" in r.stderr]
    assert len(through) == 1, (
        f"{len(through)} starts recovered the same abandoned lock and ran concurrently"
    )
    assert len(refused) == contenders - 1, (
        "every start but the winner has to be refused:\n"
        + "\n---\n".join(r.stdout + r.stderr for r in results)
    )


def _unreapable_lookalike(port: int) -> tuple[subprocess.Popen, int]:
    """A lookalike that stays visible to `kill -0` even after SIGKILL, plus the parent holding it.

    SIGKILL cannot be caught, but it does not make a process disappear either: until its parent
    reaps it, the pid still answers `kill -0`. Spawning the lookalike from a shell that never
    waits gives `stop` exactly what it must not mistake for success — a pid it signalled that is
    still there afterwards. Killing the parent hands the zombie to init, which reaps it.
    """
    code = "import signal,time;signal.signal(signal.SIGTERM, signal.SIG_IGN);time.sleep(120)"
    argv = " ".join(
        shlex.quote(part) for part in (sys.executable, "-c", code, "app.main:app", "--port", str(port))
    )
    parent = subprocess.Popen(
        ["/bin/sh", "-c", f"{argv} >/dev/null 2>&1 </dev/null & echo $!; exec sleep 120"],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert parent.stdout is not None
    return parent, int(parent.stdout.readline().strip())


def test_stop_says_so_when_even_sigkill_did_not_free_the_port(free_port, tmp_path, planted_pidfile) -> None:
    """"stopped" is a claim about the port, and SIGKILL is not evidence for it.

    The forced path sent SIGKILL and printed "stopped" in the same breath. SIGKILL cannot be
    ignored, but it is not instantaneous and a process wedged in the kernel can outlast it
    entirely — and the caller, believing the port free, starts again and is told someone else
    is serving it. `stop` now waits for the pid to go and reports a failure when it does not,
    which is the one answer that lets the caller tell "try again" from "look at pid N".

    The same failure must also leave the pidfile alone. It is the only record of which pid holds
    the port, and this command is the only thing that can act on it, so deleting it on the way
    out would take away the retry the caller is being told to make. `start`'s timeout path gives
    up through the same helper and inherits the guarantee.
    """
    parent, pid = _unreapable_lookalike(free_port)
    pidfile = planted_pidfile(free_port, pid)
    try:
        result = run_serve(
            "stop",
            free_port,
            tmp_path,
            extra={"AGNES_GATES_STOP_TIMEOUT": "2", "AGNES_GATES_KILL_TIMEOUT": "2"},
        )

        assert result.returncode != 0, f"a port that is still held was reported free:\n{result.stdout}"
        assert "stopped" not in result.stdout, result.stdout + result.stderr
        assert "survived SIGKILL" in result.stderr, result.stdout + result.stderr
        assert str(pid) in result.stderr, "the failure has to name the pid to look at"
        assert pidfile.exists(), "the pid still holding the port was left with nothing naming it"
        assert pidfile.read_text().strip() == str(pid), pidfile.read_text()
    finally:
        _reap(pid)
        parent.kill()
        parent.wait()


@pytest.fixture
def wedged_venv(tmp_path) -> Path:
    """A virtualenv whose `uvicorn` never binds the port AND never answers SIGTERM.

    It records its own pid beside itself rather than at a path named by an environment
    variable: `start` hands the server an enumerated environment, so a stub that needed
    something inherited to work would be testing an environment no real server is given.
    """
    binder = tmp_path / "wedged-venv" / "bin"
    binder.mkdir(parents=True)
    uvicorn = binder / "uvicorn"
    uvicorn.write_text('#!/bin/sh\ntrap \'\' TERM\necho $$ > "$0.pid"\nwhile :; do sleep 1; done\n')
    uvicorn.chmod(0o755)
    return with_stub_python(binder)


def test_giving_up_on_a_wedged_server_frees_the_port_before_start_returns(
    free_port, tmp_path, wedged_venv
) -> None:
    """The timeout path owes the same promise `stop` does: gone means gone.

    `give_up` used to `kill` and then `wait` — but the server is `nohup`ed inside a subshell, so
    it is not this shell's child and `wait` returns immediately. SIGTERM was therefore merely
    delivered, never awaited, and a server that ignores it kept the port while `give_up` deleted
    the pidfile on its way out. That left the one state nothing could clear: the port occupied,
    and `serve.sh stop` with no pidfile to act on.
    """
    result = run_start(
        free_port,
        tmp_path,
        venv=wedged_venv,
        extra={"AGNES_GATES_READY_TIMEOUT": "3", "AGNES_GATES_STOP_TIMEOUT": "2"},
    )

    assert result.returncode != 0, result.stdout
    assert "ignored SIGTERM" in result.stderr, result.stdout + result.stderr
    pid = int((wedged_venv / "bin" / "uvicorn.pid").read_text().strip())
    try:
        with pytest.raises(OSError):
            os.kill(pid, 0)  # gone by the time `start` returned, not merely signalled
    finally:
        _reap(pid)
    assert not (REPO / "web" / "gates" / "output" / f"uvicorn-{free_port}.pid").exists()


@pytest.fixture
def env_recording_venv(tmp_path) -> Path:
    """A stub uvicorn that records, beside itself, the environment it was handed."""
    binder = tmp_path / "env-venv" / "bin"
    binder.mkdir(parents=True)
    uvicorn = binder / "uvicorn"
    uvicorn.write_text("#!/bin/sh\nexport -p >\"$0.env\"\nexit 1\n")
    uvicorn.chmod(0o755)
    return with_stub_python(binder)


def _recorded_env(venv: Path) -> dict[str, str]:
    """Parse the stub's `export -p` dump into the environment the server actually got."""
    handed: dict[str, str] = {}
    for line in (venv / "bin" / "uvicorn.env").read_text().splitlines():
        line = line.removeprefix("export ").removeprefix("declare -x ")
        name, sep, value = line.partition("=")
        if sep:
            handed[name] = shlex.split(value)[0] if value else ""
    return handed


def test_the_gate_server_never_inherits_a_real_instances_state(free_port, tmp_path, env_recording_venv) -> None:
    """This server runs unauthenticated, so its whole environment is enumerated, not inherited.

    `start` sets LOCAL_DEV_MODE=1 — no login, every request an admin — and used to pin only the
    handful of variables somebody had thought of, passing the rest of the caller's environment
    straight through. That is the wrong default for a server with no authentication in front of
    it: the app reads its vault key, its OAuth encryption key, a coordination backend and a Redis
    URL from the environment too, and the set grows with the app. Nothing arrives now unless this
    script puts it there.
    """
    result = run_start(
        free_port,
        tmp_path,
        venv=env_recording_venv,
        extra={
            "STATE_DIR": "/somebody/elses/state",
            "CONFIG_DIR": "/somebody/elses/config",
            "DATABASE_URL": "postgresql://user:pw@prod/agnes",
            "AGNES_DB_URL": "postgresql://user:pw@prod/agnes",
            "AGNES_VAULT_KEY": "a-real-instances-vault-key",
            "AGNES_OAUTH_ENC_KEY": "a-real-instances-oauth-key",
            "AGNES_COORDINATION_BACKEND": "redis",
            "AGNES_REDIS_URL": "redis://prod/0",
            "AGNES_BOOTSTRAP_TOKEN": "a-real-instances-bootstrap-token",
            "ANTHROPIC_API_KEY": "a-real-key",
        },
    )

    assert result.returncode != 0, result.stdout
    handed = _recorded_env(env_recording_venv)
    data = Path(handed["DATA_DIR"])
    assert data == tmp_path / "data", handed
    assert Path(handed["STATE_DIR"]) == data / "state", handed
    assert Path(handed["CONFIG_DIR"]) == REPO / "config", handed
    assert handed["DATABASE_URL"] == f"{STUB_DATABASE_URL}agnes_gates_{free_port}", handed
    for hostile in (
        "AGNES_DB_URL",
        "AGNES_VAULT_KEY",
        "AGNES_OAUTH_ENC_KEY",
        "AGNES_COORDINATION_BACKEND",
        "AGNES_REDIS_URL",
        "AGNES_BOOTSTRAP_TOKEN",
        "ANTHROPIC_API_KEY",
    ):
        assert not handed.get(hostile), f"{hostile} reached the unauthenticated server: {handed}"
