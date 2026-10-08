"""Request-path half of the freshness-based Google group resync.

``schedule_if_stale`` runs on every authenticated request, so what matters
here is that it never does I/O on the request thread, submits at most one
background task per user per interval, and skips identities whose groups do
not come from Google. The Postgres-backed half (the persisted clock, the
actual sync, audit, the self-heal sharing the clock) is in
``tests/db_pg/test_google_group_resync_pg.py``.
"""

from __future__ import annotations

import time

import pytest

from app.auth import group_resync


class _RecordingExecutor:
    def __init__(self) -> None:
        self.submitted: list[tuple] = []

    def submit(self, fn, *args):
        self.submitted.append(args)


@pytest.fixture
def executor(monkeypatch):
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", "")
    group_resync._reset_for_tests()
    ex = _RecordingExecutor()
    monkeypatch.setattr(group_resync, "_get_executor", lambda: ex)
    yield ex
    group_resync._reset_for_tests()


def _user(**kw):
    return {"id": "u1", "email": "u1@example.com", "kind": "human", **kw}


def test_stale_user_schedules_one_background_resync(executor):
    assert group_resync.schedule_if_stale(_user()) is True
    assert executor.submitted == [("u1", "u1@example.com")]


def test_burst_of_requests_schedules_once(executor):
    for _ in range(50):
        group_resync.schedule_if_stale(_user())
    assert len(executor.submitted) == 1


def test_inflight_task_blocks_a_second_one_even_after_the_window(executor):
    group_resync.schedule_if_stale(_user())
    group_resync._next_due["u1"] = 0.0  # window elapsed, task still running
    assert group_resync.schedule_if_stale(_user()) is False
    assert len(executor.submitted) == 1


def test_schedules_again_after_the_interval(executor):
    group_resync.schedule_if_stale(_user())
    group_resync._inflight.discard("u1")  # task finished
    assert group_resync.schedule_if_stale(_user()) is False, "still inside the interval"
    group_resync._next_due["u1"] = time.monotonic() - 1
    assert group_resync.schedule_if_stale(_user()) is True
    assert len(executor.submitted) == 2


def test_users_are_deduped_independently(executor):
    group_resync.schedule_if_stale(_user())
    group_resync.schedule_if_stale(_user(id="u2", email="u2@example.com"))
    assert len(executor.submitted) == 2


@pytest.mark.parametrize(
    "user",
    [
        _user(kind="service"),
        _user(kind="system"),
        _user(token_type="agent_pat"),
        {"id": "u1"},
        None,
        object(),  # a restricted principal is a dataclass, not a dict
    ],
    ids=["service", "system", "agent-pat", "no-email", "none", "principal"],
)
def test_non_human_identities_are_skipped(executor, user):
    assert group_resync.schedule_if_stale(user) is False
    assert executor.submitted == []


def test_skipped_without_google_sync_configured(executor, monkeypatch):
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_SUBJECT", raising=False)
    assert group_resync.schedule_if_stale(_user()) is False
    assert executor.submitted == []


def test_background_task_failure_releases_the_user(monkeypatch):
    group_resync._reset_for_tests()
    group_resync._inflight.add("u1")

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(group_resync, "resync_user", boom)
    group_resync._background_resync("u1", "u1@example.com")  # must not raise
    assert "u1" not in group_resync._inflight
    # Retry soon, not after a full interval: nothing persisted says "tried".
    remaining = group_resync._next_due["u1"] - time.monotonic()
    assert 0 < remaining <= group_resync._ERROR_RETRY_SECONDS


def test_duckdb_backend_is_a_clean_no_op(e2e_env, monkeypatch):
    """The clock is Postgres-only; on DuckDB the background path neither
    raises nor calls Google."""
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", "")
    import app.auth.group_sync as gs

    monkeypatch.setattr(gs, "fetch_user_groups", lambda e: pytest.fail("Google must not be called"))
    from src.repositories import use_pg

    assert not use_pg()
    out = group_resync.resync_user("u1", "u1@example.com", min_age_seconds=900, trigger="freshness")
    assert out == "unsupported"
    group_resync.record_attempt("u1", "applied", applied=True)  # no-op, no raise


# --- the resolver seam: session cookie, PAT / CLI, MCP bearer ----------------


@pytest.fixture
def scheduled(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(group_resync, "schedule_if_stale", lambda user: calls.append(user) or True)
    return calls


def test_session_token_request_schedules(seeded_app, scheduled):
    client = seeded_app["client"]
    r = client.get("/api/me", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"})
    assert r.status_code == 200
    assert [u["id"] for u in scheduled] == ["analyst1"]


def test_pat_request_schedules(seeded_app, scheduled):
    """The CLI and MCP clients authenticate with a PAT through the same
    resolver — ``resolve_token_to_user`` is the one seam."""
    client = seeded_app["client"]
    r = client.post(
        "/auth/tokens",
        json={"name": "cli", "expires_in_days": 30},
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert r.status_code in (200, 201), r.text
    pat = r.json()["token"]
    scheduled.clear()

    from app.auth.pat_resolver import resolve_token_to_user

    user, reason = resolve_token_to_user(None, pat)
    assert reason is None and user["id"] == "analyst1"
    assert [u["id"] for u in scheduled] == ["analyst1"]


def test_failed_submit_does_not_hold_off_the_next_request(executor, monkeypatch):
    class _Dead:
        def submit(self, fn, *args):
            raise RuntimeError("cannot schedule new futures after shutdown")

    monkeypatch.setattr(group_resync, "_get_executor", lambda: _Dead())
    assert group_resync.schedule_if_stale(_user()) is False
    assert "u1" not in group_resync._next_due and "u1" not in group_resync._inflight
    monkeypatch.setattr(group_resync, "_get_executor", lambda: executor)
    assert group_resync.schedule_if_stale(_user()) is True


def test_tracked_users_stay_bounded(executor, monkeypatch):
    monkeypatch.setattr(group_resync, "_MAX_TRACKED_USERS", 10)
    past = time.monotonic() - 1
    for i in range(10):
        group_resync._next_due[f"old{i}"] = past
    group_resync.schedule_if_stale(_user())
    assert set(group_resync._next_due) == {"u1"}


def test_storage_api_token_path_schedules(seeded_app, scheduled, monkeypatch):
    """`X-StorageApi-Token` bypasses resolve_token_to_user; it schedules too."""
    import app.auth.keboola_header as kh
    from src.repositories import users_repo

    analyst = users_repo().get_by_id("analyst1")
    monkeypatch.setattr(kh, "enabled", lambda: True)
    monkeypatch.setattr(kh, "resolve_header_user", lambda token, request: (dict(analyst), None))
    r = seeded_app["client"].get("/api/me", headers={"X-StorageApi-Token": "kbc-token"})
    assert r.status_code == 200, r.text
    assert [u["id"] for u in scheduled] == ["analyst1"]
