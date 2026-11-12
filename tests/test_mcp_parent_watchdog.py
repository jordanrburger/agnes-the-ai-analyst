from __future__ import annotations

import json
import os
import pathlib
import signal
import subprocess
import sys

import pytest

from tests._wait import wait_until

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
        wait_until(lambda: not _alive(server_pid), timeout=20, interval=0.1)
    finally:
        if _alive(server_pid):
            os.kill(server_pid, signal.SIGKILL)
        os.close(write_fd)
