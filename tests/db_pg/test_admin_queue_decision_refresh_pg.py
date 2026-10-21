from __future__ import annotations

import asyncio

import pytest

from app.services import admin_queue_notify as aqn

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _queued():
    from src.repositories import jobs_repo

    return [j for j in jobs_repo().list(kind="admin-queue-notifications", limit=50) if j["status"] == "queued"]


@pytest.fixture
def pg_only(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("The admin queue notifications are Postgres-only (A3 ratchet)")
    return seeded_app_both


def test_a_burst_of_requests_queues_the_job_once(pg_only):
    before = len(_queued())
    for _ in range(4):
        aqn.request_refresh()
    assert len(_queued()) == before + 1


def test_a_decision_during_a_running_refresh_still_queues_one(pg_only):
    from src.repositories import jobs_repo

    running = jobs_repo().enqueue("admin-queue-notifications", {}, idempotency_key="admin-queue-notifications")
    from sqlalchemy import text

    with jobs_repo()._engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET status = 'running' WHERE id = :i"), {"i": running["id"]})
    before = len(_queued())
    aqn.request_refresh()
    aqn.request_refresh()
    assert len(_queued()) == before + 1


def test_resolving_an_issue_queues_a_refresh_right_away(pg_only):
    c = pg_only["client"]
    created = c.post(
        "/api/issues", json={"title": "Broken", "body": "x", "kind": "bug"}, headers=_auth(pg_only["analyst_token"])
    )
    assert created.status_code == 201, created.text
    before = len(_queued())
    done = c.post(f"/api/admin/issues/{created.json()['id']}/resolve", json={}, headers=_auth(pg_only["admin_token"]))
    assert done.status_code == 200, done.text
    assert len(_queued()) == before + 1


def test_a_refused_decision_queues_nothing(pg_only):
    c = pg_only["client"]
    before = len(_queued())
    missing = c.post("/api/admin/issues/iss_nope/resolve", json={}, headers=_auth(pg_only["admin_token"]))
    assert missing.status_code == 404
    assert len(_queued()) == before


def test_the_decorator_refreshes_after_a_sync_and_an_async_handler(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(aqn, "request_refresh", lambda: calls.append("refresh"))

    @aqn.refreshes_admin_queue
    def sync_handler(value):
        return value + 1

    @aqn.refreshes_admin_queue
    async def async_handler(value):
        return value + 2

    assert sync_handler(1) == 2
    assert asyncio.run(async_handler(1)) == 3
    assert calls == ["refresh", "refresh"]


def test_the_decorator_stays_silent_when_the_handler_raises(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(aqn, "request_refresh", lambda: calls.append("refresh"))

    @aqn.refreshes_admin_queue
    async def refused():
        raise RuntimeError("no")

    with pytest.raises(RuntimeError):
        asyncio.run(refused())
    assert calls == []


def test_a_queue_that_cannot_be_reached_never_fails_the_decision(monkeypatch, caplog):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    attempts: list[str] = []

    def boom():
        attempts.append("jobs_repo")
        raise RuntimeError("queue down")

    monkeypatch.setattr("src.repositories.jobs_repo", boom)
    caplog.set_level("WARNING", logger=aqn.logger.name)
    assert aqn.request_refresh() is None
    assert attempts == ["jobs_repo"]
    assert [r.getMessage() for r in caplog.records if r.name == aqn.logger.name] == [
        "admin-queue-notifications: could not queue a refresh after a decision"
    ]


def test_the_duckdb_backend_queues_nothing(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)

    def boom():
        raise AssertionError("must not be reached")

    monkeypatch.setattr("src.repositories.jobs_repo", boom)
    aqn.request_refresh()
