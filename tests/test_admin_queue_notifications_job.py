from __future__ import annotations

_ROW = "admin-queue-notifications"


def test_row_present_on_postgres_every_five_minutes(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert row[1] == "every 5m"
    assert row[2] == "/api/jobs" and row[3] == "POST" and row[5] == _ENQUEUE_BODIES[_ROW]
    assert _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


def test_row_absent_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from services.scheduler.__main__ import build_jobs

    assert _ROW not in {j[0] for j in build_jobs()}


def test_kind_is_registered_on_the_light_lane_without_retry():
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS, LIGHT_LANE

    register_all_kinds()
    assert JOB_KINDS[_ROW].lane == LIGHT_LANE
    assert JOB_KINDS[_ROW].retry_in_seconds is None


def test_handler_skips_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from app.services.admin_queue_notify import run_admin_queue_notifications

    assert run_admin_queue_notifications({}) == {"status": "skipped", "reason": "requires_postgres_backend"}


def test_only_decision_queues_are_notified():
    from app.services.admin_queue_notify import _decision_queue_keys

    keys = set(_decision_queue_keys())
    assert {"store_submissions", "store_verification", "agent_share_requests", "memory_items"} <= keys
    assert "store_lint" not in keys and "ungranted_plugins" not in keys
    assert "sync_failures" not in keys


def test_titles_read_as_a_sentence_without_a_trailing_period():
    from app.services.admin_queue_notify import queue_title

    assert queue_title(3, "submissions need review before publishing.") == "3 submissions need review before publishing"
