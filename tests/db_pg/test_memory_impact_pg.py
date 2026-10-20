from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import json
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

NOW = datetime(2026, 10, 11, 12, tzinfo=UTC)


class World:
    def __init__(self, engine):
        self.engine = engine
        self.run_id = None
        self.n = 0

    def _exec(self, sql, **params):
        with self.engine.begin() as conn:
            conn.execute(sa.text(sql), params)

    def topic_run(self, topics):
        self.run_id = "run1"
        self._exec(
            "INSERT INTO session_topic_runs (id, created_at, completed_at, status) VALUES ('run1', :t, :t, 'active')",
            t=NOW - timedelta(days=1),
        )
        for topic_id, name in topics.items():
            self._exec(
                "INSERT INTO session_topics (run_id, topic_id, size, centroid, provisional_name) "
                "VALUES ('run1', :id, 1, ARRAY[0.0]::real[], :name)",
                id=topic_id,
                name=name,
            )

    def conversation(self, thread, *, topic, succeeded, used_item):
        self._exec(
            "INSERT INTO session_facets (source, thread_id, conversation_end, extracted_at, model, prompt_version, "
            "task_succeeded) VALUES ('chat', :th, :end, :end, 'm', 3, :ok)",
            th=thread,
            end=NOW - timedelta(days=2),
            ok=succeeded,
        )
        if topic is not None:
            self._exec(
                "INSERT INTO session_topic_assignments (run_id, source, thread_id, topic_id, assigned_at) "
                "VALUES (:run, 'chat', :th, :topic, :t)",
                run=self.run_id,
                th=thread,
                topic=topic,
                t=NOW,
            )
        if used_item:
            self._exec(
                "INSERT INTO memory_items (id, status, current_revision, provenance) "
                "VALUES (:id, 'active', 1, 'proposal') ON CONFLICT DO NOTHING",
                id="m_used",
            )
            self._exec(
                "INSERT INTO memory_item_usage (source, thread_id, item_id, revision, kind, first_seen_at) "
                "VALUES ('chat', :th, 'm_used', 1, 'delivered', :t)",
                th=thread,
                t=NOW - timedelta(days=2),
            )

    def proposal(self, *, status, signal_kind="user_taught", edited_fields=None):
        self.n += 1
        decided = status in ("applied", "rejected")
        payload = {"statement": "s", "scope": "all", "edited_fields": edited_fields or []}
        self._exec(
            "INSERT INTO improvement_proposals (id, action, status, subject, payload, created_at, decided_at) "
            "VALUES (:id, 'create', :status, 's', CAST(:payload AS jsonb), :t, :d)",
            id=f"p{self.n}",
            status=status,
            payload=json.dumps(payload),
            t=NOW - timedelta(days=1),
            d=NOW - timedelta(hours=1) if decided else None,
        )
        self._exec(
            "INSERT INTO improvement_proposal_evidence (id, proposal_id, evidence_kind, evidence_key, signal_kind, "
            "source, thread_id) VALUES (:e, :p, 'signal', :e, :kind, 'chat', 't')",
            e=f"pev{self.n}",
            p=f"p{self.n}",
            kind=signal_kind,
        )


@pytest.fixture
def w(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    return World(pg_engine_with_schema)


def test_impact_compares_attributed_conversations_with_their_topics(w):
    from src.corporate_memory.impact import compute_impact

    w.topic_run({1: "bench questions", 2: "returns"})
    w.conversation("c1", topic=1, succeeded=True, used_item=True)
    w.conversation("c2", topic=1, succeeded=False, used_item=False)
    w.conversation("c3", topic=1, succeeded=True, used_item=False)
    w.conversation("c4", topic=2, succeeded=False, used_item=False)
    body = compute_impact(days=14, now=NOW)
    assert (body["conversations_attributed"], body["attributed_success_rate"], body["items_delivered"]) == (1, 1.0, 1)
    assert body["comparison"] == {
        "basis": "same_topics",
        "unattributed_conversations": 2,
        "unattributed_success_rate": 0.5,
    }
    assert [(t["name"], t["attributed"], t["unattributed"]) for t in body["topics"]] == [("bench questions", 1, 2)]


def test_without_topics_impact_compares_with_all_chat_conversations(w):
    from src.corporate_memory.impact import compute_impact

    w.conversation("c1", topic=None, succeeded=True, used_item=True)
    w.conversation("c2", topic=None, succeeded=False, used_item=False)
    assert compute_impact(days=14, now=NOW)["comparison"] == {
        "basis": "all_conversations",
        "unattributed_conversations": 1,
        "unattributed_success_rate": 0.0,
    }


def test_shares_count_decided_proposals_and_each_proposals_latest_check(w):
    from src.corporate_memory.impact import compute_impact

    w.proposal(status="applied")
    w.proposal(status="rejected")
    w.proposal(status="unverified")
    for n, status in ((1, "verified"), (1, "unverified"), (2, "verified")):
        w._exec(
            "INSERT INTO memory_check_evaluations (id, proposal_id, trigger, status, runs_per_arm, margin, started_at) "
            "VALUES (:id, :p, 'proposal', :s, 3, 0.5, :t)",
            id=f"e{n}{status}",
            p=f"p{n}",
            s=status,
            t=NOW - timedelta(hours=10 if status == "verified" and n == 1 else 5),
        )
    body = compute_impact(days=14, now=NOW)
    assert (body["proposals_created"], body["proposals_open"], body["share_approved"]) == (3, 1, 0.5)
    assert body["share_verified"] == 0.5
    assert (body["proposals_decided"], body["proposals_applied"]) == (2, 1)
    assert (body["proposals_checked"], body["proposals_verified"]) == (2, 1)


def test_counts_behind_the_shares_are_zero_when_nothing_was_decided_or_checked(w):
    from src.corporate_memory.impact import compute_impact

    w.proposal(status="unverified")
    body = compute_impact(days=14, now=NOW)
    assert (body["proposals_decided"], body["proposals_checked"]) == (0, 0)
    assert (body["share_approved"], body["share_verified"]) == (None, None)


def test_pipeline_reports_judgement_by_signal_kind(w):
    from src.repositories import improvement_proposals_repo

    w.proposal(status="applied", edited_fields=[])
    w.proposal(status="applied", edited_fields=["statement"])
    w.proposal(status="rejected", signal_kind="user_corrected")
    w.proposal(status="unverified", signal_kind="user_corrected")
    rows = {r["signal_kind"]: r for r in improvement_proposals_repo().judgement_since(NOW - timedelta(days=7), reader=MemoryReader.organisation())}
    assert (rows["user_taught"]["approved_as_is"], rows["user_taught"]["approved_edited"]) == (1, 1)
    assert (rows["user_corrected"]["rejected"], rows["user_corrected"]["open"]) == (1, 1)


def test_pipeline_counts_an_open_proposal_once_however_many_signal_kinds_back_it(w):
    from src.corporate_memory.loop_health import pipeline

    w.proposal(status="unverified", signal_kind="user_taught")
    w._exec(
        "INSERT INTO improvement_proposal_evidence (id, proposal_id, evidence_kind, evidence_key, signal_kind, "
        "source, thread_id) VALUES ('pev-extra', 'p1', 'signal', 'pev-extra', 'user_corrected', 'chat', 't')"
    )
    body = pipeline(days=7, now=NOW, config={})
    assert sum(row["open"] for row in body["judgement"]) == 2
    assert body["proposals_open"] == 1
    w._exec(
        "INSERT INTO improvement_proposals (id, action, status, subject, payload, created_at) "
        "VALUES ('p-bare', 'create', 'unverified', 's', CAST(:payload AS jsonb), :t)",
        payload=json.dumps({"statement": "s", "scope": "all"}),
        t=NOW - timedelta(days=1),
    )
    assert pipeline(days=7, now=NOW, config={})["proposals_open"] == 2
