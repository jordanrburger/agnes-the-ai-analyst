from __future__ import annotations

import threading
import time

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from app.auth.jwt import create_access_token
from src.people import snapshot

from ._parity_sweep_util import build_seeded_client
from .test_people_api_pg import _auth, _seed_directory, _set_switches
from .test_people_api_pg import pytestmark as _pg_only_mark

pytestmark = [_pg_only_mark]


@pytest.fixture
def search(tmp_path, monkeypatch, pg_engine):
    from app.coordination import reset_coordination_for_tests

    monkeypatch.setattr(snapshot, "_unavailable_until", 0.0)
    reset_coordination_for_tests()
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _set_switches(tmp_path)
    _seed_directory(client, admin_token)
    analyst = create_access_token("analyst1", "analyst@test.com")

    def names(q):
        body = client.get("/api/directory/people", params={"q": q}, headers=_auth(analyst)).json()
        return [i["name"] for i in body["data"]]

    yield names
    reset_coordination_for_tests()


def test_a_write_elsewhere_is_seen_once_the_shared_generation_moves(search):
    from src.repositories import users_repo

    assert search("Zebulon") == []
    event.remove(Engine, "before_cursor_execute", snapshot._on_execute)
    event.remove(Engine, "commit", snapshot._on_commit)
    try:
        users_repo().create(id="zeb1", email="zeb@test.com", name="Zebulon")
    finally:
        event.listen(Engine, "before_cursor_execute", snapshot._on_execute)
        event.listen(Engine, "commit", snapshot._on_commit)
    assert search("Zebulon") == []
    snapshot._bump_shared_generation()
    assert search("Zebulon") == ["Zebulon"]


def test_a_committed_write_moves_the_shared_generation(search):
    from src.repositories import users_repo

    search("anyone")
    before = snapshot._read_shared_generation()
    users_repo().create(id="zeb2", email="zeb2@test.com", name="Zebulon Two")
    assert snapshot._read_shared_generation() > before
    assert search("Zebulon Two") == ["Zebulon Two"]


def test_an_unreachable_generation_store_does_not_hold_a_search(search, monkeypatch):
    stuck = threading.Event()
    calls: list[int] = []

    def hangs() -> int:
        calls.append(1)
        stuck.wait(5)
        return 0

    monkeypatch.setattr(snapshot, "_read_shared_generation", hangs)
    started = time.monotonic()
    search("anyone")
    search("anyone")
    stuck.set()
    assert time.monotonic() - started < 2
    assert len(calls) == 1
