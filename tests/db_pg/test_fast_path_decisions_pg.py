from __future__ import annotations

from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def decisions(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import fast_path_decisions_repo

    return fast_path_decisions_repo()


def _row(turn, flagged, user="u1"):
    return {
        "source": "analyst",
        "thread_id": "t1",
        "turn_index": turn,
        "user_id": user,
        "decided_at": datetime(2026, 11, 24, tzinfo=UTC),
        "score": 0.9 if flagged else 0.1,
        "flagged": flagged,
    }


def test_one_early_analysis_closes_every_earlier_flag_of_its_pass(decisions):
    decisions.record([_row(0, True), _row(1, False), _row(2, True)])
    assert decisions.pending_flag(source="analyst", thread_id="t1") == 2
    decisions.mark_analysed(
        source="analyst", thread_id="t1", turn_index=2, at=datetime.now(UTC), status="analysed", signals=[]
    )
    assert decisions.pending_flag(source="analyst", thread_id="t1") is None
    statuses = {r["turn_index"]: r["analysis_status"] for r in decisions.since(datetime(2026, 1, 1, tzinfo=UTC))}
    assert statuses == {0: "covered", 1: None, 2: "analysed"}
    assert decisions.last_turn_index(source="analyst", thread_id="t1") == 2


def test_a_purge_removes_the_thread_and_the_person(decisions):
    decisions.record([_row(0, True), _row(1, True, user="u2")])
    assert decisions.delete_for_user("u2") == 1
    assert decisions.delete_threads([("analyst", "t1")]) == 1
    assert decisions.since(datetime(2026, 1, 1, tzinfo=UTC)) == []
