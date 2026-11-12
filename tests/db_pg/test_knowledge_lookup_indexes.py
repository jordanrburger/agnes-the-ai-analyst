from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


def _plan_of(engine, call):
    seen: list[tuple[str, object]] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        seen.append((statement, parameters))

    sa.event.listen(engine, "before_cursor_execute", capture)
    try:
        call()
    finally:
        sa.event.remove(engine, "before_cursor_execute", capture)
    statement, parameters = seen[-1]
    with engine.connect() as conn:
        conn.exec_driver_sql("SET enable_seqscan = off")
        return json.dumps(conn.exec_driver_sql(f"EXPLAIN (FORMAT JSON) {statement}", parameters).scalar())


def test_the_decisions_page_retire_lookup_reads_its_index(pg_engine_at_head):
    from src.corporate_memory.scope import MemoryReader
    from src.repositories.improvement_proposals_pg import ImprovementProposalsPgRepository

    repo = ImprovementProposalsPgRepository(pg_engine_at_head)
    plan = _plan_of(repo._engine, lambda: repo.retire_targets_by_decision(["d1"], reader=MemoryReader.organisation()))
    assert "idx_improvement_proposals_retire_decision" in plan


@pytest.mark.parametrize("lookup", ["prefix", "suffix"])
def test_knowledge_report_lookups_read_the_open_rows_index(pg_engine_at_head, lookup):
    from src.repositories.notifications_inbox_pg import NotificationsInboxPgRepository

    repo = NotificationsInboxPgRepository(pg_engine_at_head)
    if lookup == "prefix":
        plan = _plan_of(repo._engine, lambda: repo.open_by_event_prefix("knowledge_report", "knowledge_report:abc|"))
    else:
        plan = _plan_of(
            repo._engine,
            lambda: repo.open_by_event_suffix("knowledge_report", "knowledge_report:", "|issue_report|i1"),
        )
    assert "idx_notifications_target" in plan
