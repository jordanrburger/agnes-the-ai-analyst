from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa

from app.services import admin_dashboard, memory_queue_counts
from app.services import admin_queue_notify as aqn
from app.web.admin_signals import ZONE_NEEDS_FIXING, ZONE_NEEDS_YOU
from src.corporate_memory.scope import MemoryReader
from src.repositories.admin_queue_items_pg import QUEUE_KEYS

pytestmark = pytest.mark.pg_only

MEMORY_TILES = ("memory_review", "memory_conflicts", "open_questions", "source_gaps")
ORG = MemoryReader.organisation()


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Memory queues are Postgres-only")
    from src.repositories import improvement_proposals_repo

    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: True if keys == ("corporate_memory_v2", "enabled") else default,
    )
    admin_dashboard.invalidate_cache()
    yield improvement_proposals_repo()
    admin_dashboard.invalidate_cache()


def _needs_you() -> dict:
    return {r.key: r for r in admin_dashboard.resolve_zone(ZONE_NEEDS_YOU)}


def _needs_fixing() -> dict:
    return {r.key: r for r in admin_dashboard.resolve_zone(ZONE_NEEDS_FIXING)}


def _proposal(repo, *, action="create", target_kind="memory", subject="s"):
    return repo.create(
        action=action,
        subject=subject,
        target_id="mem_1" if action == "resolve_conflict" else None,
        payload={"statement": subject},
        target_kind=target_kind,
    )["id"]


def _evaluation(repo, proposal_id, *, status="unverified", reason=None, proposal_status="unverified", started="now()"):
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE improvement_proposals SET status = :s WHERE id = :id"),
            {"s": proposal_status, "id": proposal_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_evaluations (id, proposal_id, trigger, status, reason, runs_per_arm, margin, "
                f"started_at) VALUES (:id, :p, 'proposal', :st, :r, 3, 0.1, {started})"
            ),
            {"id": "ev_" + uuid.uuid4().hex[:10], "p": proposal_id, "st": status, "r": reason},
        )


def test_a_fresh_instance_shows_no_memory_tile(world):
    assert not set(MEMORY_TILES) & set(_needs_you())
    assert "memory_checks_failed" not in _needs_fixing()


def test_each_tile_counts_exactly_what_its_queue_lists(world):
    for i in range(3):
        _proposal(world, subject=f"p{i}")
    for i in range(2):
        _proposal(world, action="resolve_conflict", subject=f"c{i}")
    _proposal(world, target_kind="source_gap")

    tiles = _needs_you()

    assert tiles["memory_review"].count == len(world.list(target_kind="memory", limit=200, reader=ORG)) == 5
    assert (
        tiles["memory_conflicts"].count
        == len(world.list(target_kind="memory", action="resolve_conflict", limit=200, reader=ORG))
        == 2
    )
    assert tiles["source_gaps"].count == len(world.list(target_kind="source_gap", limit=200, reader=ORG)) == 1
    assert tiles["memory_review"].signal.href == "/admin/improvement"
    assert tiles["memory_conflicts"].signal.href == "/admin/improvement/conflicts"
    assert tiles["source_gaps"].signal.href == "/admin/improvement/source-gaps"


def test_the_tiles_read_the_same_counts_as_the_inbox_items(world):
    for i in range(4):
        _proposal(world, subject=f"p{i}")
    tiles = _needs_you()

    for key in ("memory_review", "open_questions", "source_gaps"):
        expected = aqn.ROLLED_UP_QUEUES[key].count() or 0
        assert (tiles[key].count if key in tiles else 0) == expected


def test_open_questions_tile_counts_what_the_questions_page_counts(world):
    from src.corporate_memory.open_questions import count_open_questions
    from src.repositories import memory_signals_repo
    from src.repositories.memory_signals_pg import ORIGIN_OPEN_QUESTION

    for i in range(3):
        memory_signals_repo().record_direct(
            origin=ORIGIN_OPEN_QUESTION,
            source="chat",
            thread_id=f"t{i}",
            user_id="analyst1",
            subject=f"Who owns metric {i}?",
            statement=f"Who owns metric {i}?",
            pii_findings=[],
            confirmed_by_user=None,
            signal_kind="knowledge_missing",
        )

    assert _needs_you()["open_questions"].count == 3
    assert count_open_questions() == 3
    assert _needs_you()["open_questions"].signal.href == "/admin/improvement/questions"


def test_couldnt_check_matches_the_review_pages_couldnt_check_label(world):
    for reason in ("error", "budget_exhausted", "stale", "incomplete", "no_checks", "audience_not_checkable", None):
        _evaluation(world, _proposal(world), reason=reason)
    for reason in ("no_lift", "regression"):
        _evaluation(world, _proposal(world), reason=reason)
    _evaluation(world, _proposal(world), status="verified", proposal_status="verified")
    _evaluation(world, _proposal(world), status="running", proposal_status="evaluating")
    _proposal(world)

    assert _needs_fixing()["memory_checks_failed"].count == 7


def test_only_the_latest_evaluation_decides_whether_a_check_could_not_run(world):
    retried = _proposal(world)
    _evaluation(world, retried, reason="error", started="now() - interval '1 hour'")
    _evaluation(world, retried, status="verified", proposal_status="verified")
    still_broken = _proposal(world)
    _evaluation(world, still_broken, status="verified", started="now() - interval '1 hour'")
    _evaluation(world, still_broken, reason="error")

    assert _needs_fixing()["memory_checks_failed"].count == 1


def test_decided_proposals_leave_the_couldnt_check_count(world):
    pid = _proposal(world)
    _evaluation(world, pid, reason="error")
    assert _needs_fixing()["memory_checks_failed"].count == 1

    with world._engine.begin() as conn:
        conn.execute(sa.text("UPDATE improvement_proposals SET status = 'rejected' WHERE id = :id"), {"id": pid})
    memory_queue_counts.invalidate_counts()

    assert "memory_checks_failed" not in _needs_fixing()


def test_a_memory_disabled_instance_shows_no_memory_tile(world, monkeypatch):
    _proposal(world)
    _evaluation(world, _proposal(world), reason="error")
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: False if keys == ("corporate_memory_v2", "enabled") else default,
    )
    memory_queue_counts.invalidate_counts()

    assert not set(MEMORY_TILES) & set(_needs_you())
    assert "memory_checks_failed" not in _needs_fixing()
    assert not any(r.failed for r in admin_dashboard.resolve_zone(ZONE_NEEDS_YOU))


def test_counts_are_memoised_and_a_decision_clears_the_memo(world):
    _proposal(world)
    assert _needs_you()["memory_review"].count == 1
    _proposal(world)
    assert _needs_you()["memory_review"].count == 1

    @aqn.refreshes_admin_queue
    def decide() -> None:
        return None

    decide()

    assert _needs_you()["memory_review"].count == 2


def test_the_memo_expires(world, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("app.services.memory_queue_counts.time.monotonic", lambda: clock[0])
    _proposal(world)
    assert _needs_you()["memory_review"].count == 1
    _proposal(world)
    clock[0] += memory_queue_counts.TTL_SECONDS + 1

    assert _needs_you()["memory_review"].count == 2


def test_one_failing_count_degrades_only_its_own_tile(world, monkeypatch):
    _proposal(world)
    _proposal(world, target_kind="source_gap")

    def boom(*args, **kwargs):
        raise RuntimeError("count failed")

    monkeypatch.setattr(
        type(world), "count_open", lambda self, target_kind, **kw: boom() if target_kind == "memory" else 1
    )
    tiles = _needs_you()

    assert tiles["memory_review"].failed
    assert tiles["memory_review"].as_dict()["count"] == 0
    assert not tiles["source_gaps"].failed
    assert tiles["source_gaps"].count == 1


def test_a_failed_count_is_not_cached(world, monkeypatch):
    _proposal(world)
    original = type(world).count_open
    calls = []

    def flaky(self, target_kind, **kw):
        calls.append(target_kind)
        if len(calls) == 1:
            raise RuntimeError("once")
        return original(self, target_kind, **kw)

    monkeypatch.setattr(type(world), "count_open", flaky)

    assert _needs_you()["memory_review"].failed
    assert _needs_you()["memory_review"].count == 1


def test_large_counts_are_reported_whole(world):
    for i in range(250):
        _proposal(world, subject=f"p{i}")

    assert _needs_you()["memory_review"].count == 250


def test_the_per_item_notifier_only_covers_queues_that_have_item_cards(world):
    assert set(aqn._decision_queue_keys()) == set(QUEUE_KEYS)
    assert not set(aqn._decision_queue_keys()) & aqn.ROLLED_UP_QUEUE_KEYS


def test_the_notifier_runs_clean_with_memory_tiles_present(world):
    for i in range(3):
        _proposal(world, subject=f"p{i}")
    _proposal(world, action="resolve_conflict")

    report = aqn.run_admin_queue_notifications()

    assert report["status"] == "ok"
    assert "failed" not in report["queues"].values()
    assert report["queues"]["memory_review"] == 4
    assert "memory_conflicts" not in report["queues"]


def test_conflicts_do_not_feed_the_nav_badge_twice(world):
    _proposal(world)
    _proposal(world, action="resolve_conflict")

    waiting = {r.key for r in admin_dashboard.resolve_waiting_decisions()}

    assert "memory_review" in waiting
    assert "memory_conflicts" not in waiting


def test_each_improvement_tab_counts_its_share_of_the_badge(world):
    for i in range(2):
        _proposal(world, subject=f"p{i}")
    _proposal(world, action="resolve_conflict")
    for _ in range(3):
        _proposal(world, target_kind="source_gap")
    resolved = admin_dashboard.resolve_needs_you()

    tabs = {tab["href"]: tab["count"] for tab in admin_dashboard.tab_waiting(resolved)}
    badge = {item["section"]: item["count"] for item in admin_dashboard.nav_waiting(resolved)}

    assert tabs == {"/admin/improvement": 3, "/admin/improvement/source-gaps": 3}
    assert badge["improvement"] == sum(tabs.values())


def test_a_count_started_before_a_decision_does_not_repopulate_the_memo(world):
    def compute_while_a_decision_lands() -> int:
        memory_queue_counts.invalidate_counts()
        return 7

    assert memory_queue_counts.cached_count("probe", compute_while_a_decision_lands) == 7
    assert memory_queue_counts.cached_count("probe", lambda: 0) == 0
