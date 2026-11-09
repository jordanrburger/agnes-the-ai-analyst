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

    def node(self, node_id, level, parent=None):
        self._exec(
            "INSERT INTO session_taxonomy_nodes (id, level, parent_id, name, status, created_at, updated_at) "
            "VALUES (:id, :level, :parent, :name, 'active', :t, :t)",
            id=node_id,
            name=node_id,
            level=level,
            parent=parent,
            t=NOW - timedelta(days=60),
        )

    def taxonomy(self):
        self.node("analytics", "theme")
        self.node("reporting", "category", "analytics")
        self.node("bench questions", "topic", "reporting")
        self.node("returns", "topic", "reporting")
        self.node("ops", "theme")
        self.node("billing", "category", "ops")
        self.node("invoices", "topic", "billing")

    def topic_run(self, clusters, run_id="run1", completed_days_ago=1, misc=()):
        if self.run_id is not None:
            self._exec("UPDATE session_topic_runs SET status = 'superseded' WHERE id = :id", id=self.run_id)
        self.run_id = run_id
        self._exec(
            "INSERT INTO session_topic_runs (id, created_at, completed_at, status) VALUES (:id, :t, :t, 'active')",
            id=run_id,
            t=NOW - timedelta(days=completed_days_ago),
        )
        for cluster_id, node_id in clusters.items():
            self._exec(
                "INSERT INTO session_topics (run_id, topic_id, size, centroid, provisional_name, node_id, is_misc) "
                "VALUES (:run, :id, 1, ARRAY[0.0]::real[], :name, :node, :misc)",
                run=run_id,
                id=cluster_id,
                name=f"cluster {cluster_id} of {run_id}",
                node=node_id,
                misc=cluster_id in misc,
            )

    def assign(self, thread, cluster, source="chat"):
        self._exec(
            "INSERT INTO session_topic_assignments (run_id, source, thread_id, topic_id, assigned_at) "
            "VALUES (:run, :source, :th, :topic, :t)",
            run=self.run_id,
            source=source,
            th=thread,
            topic=cluster,
            t=NOW,
        )

    def conversation(self, thread, *, topic, succeeded, used_item, source="chat"):
        self._exec(
            "INSERT INTO session_facets (source, thread_id, conversation_start, conversation_end, extracted_at, model, "
            "prompt_version, task_succeeded) VALUES (:source, :th, :end, :end, :end, 'm', 3, :ok)",
            source=source,
            th=thread,
            end=NOW - timedelta(days=2),
            ok=succeeded,
        )
        if topic is not None:
            self.assign(thread, topic, source)
        if used_item:
            self._exec(
                "INSERT INTO memory_items (id, status, current_revision, provenance) "
                "VALUES (:id, 'active', 1, 'proposal') ON CONFLICT DO NOTHING",
                id="m_used",
            )
            self._exec(
                "INSERT INTO memory_item_usage (source, thread_id, item_id, revision, kind, first_seen_at) "
                "VALUES (:source, :th, 'm_used', 1, 'delivered', :t)",
                source=source,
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


def _seed_reporting(w):
    w.taxonomy()
    w.topic_run({1: "bench questions", 2: "returns", 3: "invoices"})
    w.conversation("c1", topic=1, succeeded=True, used_item=True)
    w.conversation("c2", topic=1, succeeded=False, used_item=False)
    w.conversation("c3", topic=1, succeeded=True, used_item=False)
    w.conversation("c4", topic=2, succeeded=False, used_item=True)
    w.conversation("c5", topic=2, succeeded=False, used_item=False)
    w.conversation("c6", topic=3, succeeded=True, used_item=False)


def _by_node(rows):
    return {
        r["node_id"]: (r["attributed"], r["attributed_succeeded"], r["unattributed"], r["unattributed_succeeded"])
        for r in rows
    }


def test_impact_compares_within_topics_and_rolls_up_to_category_and_theme(w):
    from src.corporate_memory.impact import compute_impact

    _seed_reporting(w)
    body = compute_impact(days=14, now=NOW)
    assert (body["conversations_attributed"], body["attributed_success_rate"], body["items_delivered"]) == (2, 0.5, 1)
    assert body["comparison"] == {
        "basis": "same_topics",
        "unattributed_conversations": 3,
        "unattributed_success_rate": 1 / 3,
    }
    assert _by_node(body["topics"]) == {"bench questions": (1, 1, 2, 1), "returns": (1, 0, 1, 0)}
    assert _by_node(body["categories"]) == {"reporting": (2, 1, 3, 1)}
    assert _by_node(body["themes"]) == {"analytics": (2, 1, 3, 1)}
    assert body["categories"][0]["parent_id"] == "analytics"


def test_a_node_without_attributed_conversations_has_no_impact_row(w):
    from src.corporate_memory.impact import compute_impact, node_impact

    _seed_reporting(w)
    body = compute_impact(days=14, now=NOW)
    listed = {r["node_id"] for level in ("topics", "categories", "themes") for r in body[level]}
    assert {"invoices", "billing", "ops"}.isdisjoint(listed)
    impact = node_impact(since=NOW - timedelta(days=14), until=NOW)
    assert {"invoices", "billing", "ops"}.isdisjoint(impact)
    assert impact["reporting"]["unattributed_success_rate"] == 1 / 3


def test_a_refit_that_keeps_node_ids_keeps_the_comparison(w):
    from src.corporate_memory.impact import compute_impact

    _seed_reporting(w)
    before = compute_impact(days=14, now=NOW)
    w.topic_run({7: "returns", 8: "bench questions", 9: "invoices"}, run_id="run2", completed_days_ago=0)
    for thread, cluster in (("c1", 8), ("c2", 8), ("c3", 8), ("c4", 7), ("c5", 7), ("c6", 9)):
        w.assign(thread, cluster)
    after = compute_impact(days=14, now=NOW)
    for level in ("topics", "categories", "themes"):
        assert _by_node(after[level]) == _by_node(before[level])
    assert after["comparison"] == before["comparison"]


def test_a_run_fitted_before_the_taxonomy_compares_within_its_clusters_but_not_the_misc_bucket(w):
    from src.corporate_memory.impact import compute_impact

    w.topic_run({0: None, 1: None, 2: None}, misc=(0,))
    w.conversation("c1", topic=1, succeeded=True, used_item=True)
    w.conversation("c2", topic=1, succeeded=False, used_item=False)
    w.conversation("c3", topic=2, succeeded=True, used_item=False)
    w.conversation("m1", topic=0, succeeded=True, used_item=True)
    w.conversation("m2", topic=0, succeeded=True, used_item=False)
    body = compute_impact(days=14, now=NOW)
    assert body["comparison"] == {
        "basis": "same_topics",
        "unattributed_conversations": 1,
        "unattributed_success_rate": 0.0,
    }
    assert (body["topics"], body["categories"], body["themes"]) == ([], [], [])


def test_analyst_corpus_is_not_attributable_until_its_usage_is_recorded(w):
    from src.corporate_memory.impact import compute_impact

    _seed_reporting(w)
    w.conversation("a1", topic=1, succeeded=False, used_item=False, source="analyst")
    body = compute_impact(days=14, now=NOW)
    corpora = {c["corpus"]: c for c in body["corpora"]}
    assert (corpora["analyst"]["attributable"], corpora["analyst"]["conversations"]) == (False, 1)
    assert corpora["analyst"]["attributed_success_rate"] is None
    assert body["comparison"]["unattributed_conversations"] == 3

    w.conversation("a2", topic=1, succeeded=True, used_item=True, source="analyst")
    body = compute_impact(days=14, now=NOW)
    corpora = {c["corpus"]: c for c in body["corpora"]}
    assert (corpora["analyst"]["attributable"], corpora["analyst"]["conversations_attributed"]) == (True, 1)
    assert body["conversations_attributed"] == 3
    assert _by_node(body["topics"])["bench questions"] == (2, 2, 3, 1)


def test_without_topics_impact_compares_with_all_conversations(w):
    from src.corporate_memory.impact import compute_impact

    w.conversation("c1", topic=None, succeeded=True, used_item=True)
    w.conversation("c2", topic=None, succeeded=False, used_item=False)
    body = compute_impact(days=14, now=NOW)
    assert body["comparison"] == {
        "basis": "all_conversations",
        "unattributed_conversations": 1,
        "unattributed_success_rate": 0.0,
    }
    assert (body["topics"], body["categories"], body["themes"]) == ([], [], [])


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
    rows = {
        r["signal_kind"]: r
        for r in improvement_proposals_repo().judgement_since(
            NOW - timedelta(days=7), reader=MemoryReader.organisation()
        )
    }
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
