from __future__ import annotations

import json
import os
import pathlib
import signal
import subprocess
import sys
import time

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process semantics")

_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
}


def _server_env(tmp_path):
    return {**os.environ, "AGNES_CONFIG_DIR": str(tmp_path), "PYTHONPATH": str(REPO)}


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_gone(pid: int, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.1)
    return False


def test_server_exits_on_stdin_eof(tmp_path):
    p = subprocess.Popen(
        [sys.executable, "-m", "cli.main", "mcp", "serve"],
        cwd=REPO,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env=_server_env(tmp_path),
    )
    try:
        p.stdin.write(json.dumps(_INITIALIZE) + "\n")
        p.stdin.flush()
        assert json.loads(p.stdout.readline())["id"] == 1
        p.stdin.close()
        assert p.wait(timeout=15) == 0
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()


def test_server_exits_once_its_parent_is_gone_even_with_stdin_open(tmp_path):
    read_fd, write_fd = os.pipe()
    launcher = (
        "import subprocess, sys, time\n"
        "p = subprocess.Popen([sys.executable, '-m', 'cli.main', 'mcp', 'serve'], stderr=subprocess.DEVNULL)\n"
        "print(p.pid, flush=True)\n"
        "time.sleep(600)\n"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", launcher],
        cwd=REPO,
        stdin=read_fd,
        stdout=subprocess.PIPE,
        text=True,
        env=_server_env(tmp_path),
    )
    os.close(read_fd)
    server_pid = int(parent.stdout.readline())
    try:
        os.write(write_fd, (json.dumps(_INITIALIZE) + "\n").encode())
        assert json.loads(parent.stdout.readline())["id"] == 1
        parent.send_signal(signal.SIGKILL)
        parent.wait(timeout=10)
        assert _wait_gone(server_pid, 20), "agnes mcp kept running after its parent died"
    finally:
        if _alive(server_pid):
            os.kill(server_pid, signal.SIGKILL)
        os.close(write_fd)
