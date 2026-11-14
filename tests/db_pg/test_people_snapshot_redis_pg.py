from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.auth.jwt import create_access_token

from ._parity_sweep_util import build_seeded_client
from .test_people_api_pg import _auth, _seed_directory, _set_switches
from .test_people_api_pg import pytestmark as _pg_only_mark

pytestmark = [
    _pg_only_mark,
    pytest.mark.skipif(shutil.which("redis-server") is None, reason="redis-server not installed"),
]

REPO_ROOT = Path(__file__).resolve().parents[2]

WRITER = (
    "from src.people import snapshot\n"
    "from src.repositories import users_repo\n"
    "users_repo().create(id='zeb1', email='zeb@test.com', name='Zebulon')\n"
)


@pytest.fixture
def redis_url():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = subprocess.Popen(
        ["redis-server", "--port", str(port), "--save", "", "--appendonly", "no", "--bind", "127.0.0.1"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    else:
        server.terminate()
        pytest.fail("redis-server did not start")
    yield f"redis://127.0.0.1:{port}/0"
    server.terminate()
    server.wait(timeout=10)


def test_a_write_in_another_process_is_seen_by_the_next_search(tmp_path, monkeypatch, pg_engine, redis_url):
    from app.coordination import reset_coordination_for_tests

    monkeypatch.setenv("AGNES_COORDINATION_BACKEND", "redis")
    monkeypatch.setenv("AGNES_REDIS_URL", redis_url)
    from src.people import snapshot

    monkeypatch.setattr(snapshot, "RECHECK_DELAY_SECONDS", 0.0)
    reset_coordination_for_tests()
    try:
        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        _set_switches(tmp_path)
        _seed_directory(client, admin_token)
        analyst = create_access_token("analyst1", "analyst@test.com")

        def names(q):
            body = client.get("/api/directory/people", params={"q": q}, headers=_auth(analyst)).json()
            return [i["name"] for i in body["data"]]

        assert names("Zebulon") == []
        assert names("Zebulon") == []
        done = subprocess.run(
            [sys.executable, "-c", WRITER],
            cwd=REPO_ROOT,
            env=dict(os.environ),
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert done.returncode == 0, done.stderr
        assert names("Zebulon") == ["Zebulon"]
    finally:
        time.sleep(0.3)
        reset_coordination_for_tests()
