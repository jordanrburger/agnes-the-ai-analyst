from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)
SINCE = NOW - timedelta(days=30)


class World:
    def __init__(self, engine):
        self.engine = engine
        self.ordinal = 0

    def _exec(self, sql, **params):
        with self.engine.begin() as conn:
            conn.execute(sa.text(sql), params)

    def node(self, node_id, level, parent=None, status="active"):
        self._exec(
            "INSERT INTO session_taxonomy_nodes (id, level, parent_id, name, status, created_at, updated_at) "
            "VALUES (:id, :level, :parent, :name, :status, :t, :t)",
            id=node_id,
            name=node_id,
            level=level,
            parent=parent,
            status=status,
            t=NOW - timedelta(days=60),
        )

    def run(self, clusters):
        self._exec(
            "INSERT INTO session_topic_runs (id, created_at, completed_at, status) VALUES ('run1', :t, :t, 'active')",
            t=NOW - timedelta(days=1),
        )
        for cluster_id, node_id in clusters.items():
            self._exec(
                "INSERT INTO session_topics (run_id, topic_id, size, centroid, node_id) "
                "VALUES ('run1', :c, 1, ARRAY[0.0]::real[], :node)",
                c=cluster_id,
                node=node_id,
            )

    def conversation(
        self, thread, *, cluster, user="u1", ok=True, technical=False, failure=None, days_ago=2, probe=False
    ):
        self._exec(
            "INSERT INTO session_facets (source, thread_id, user_id, conversation_end, extracted_at, model, "
            "prompt_version, task_succeeded, is_technical_failure, failure_type, is_probe) "
            "VALUES ('chat', :th, :user, :end, :end, 'm', 3, :ok, :tech, :failure, :probe)",
            th=thread,
            user=user,
            end=NOW - timedelta(days=days_ago),
            ok=ok,
            tech=technical,
            failure=failure,
            probe=probe,
        )
        self._exec(
            "INSERT INTO session_topic_assignments (run_id, source, thread_id, topic_id, assigned_at) "
            "VALUES ('run1', 'chat', :th, :c, :t)",
            th=thread,
            c=cluster,
            t=NOW,
        )

    def signal(self, thread, kind, *, prompt_version=4, withdrawn=False):
        self.ordinal += 1
        self._exec(
            "INSERT INTO memory_signals (id, source, thread_id, signal_ordinal, prompt_version, signal_kind, "
            "subject, withdrawn_at) VALUES (:id, 'chat', :th, :o, :pv, :kind, 's', :w)",
            id=f"sig{self.ordinal}",
            th=thread,
            o=self.ordinal,
            pv=prompt_version,
            kind=kind,
            w=NOW if withdrawn else None,
        )

    def capture(self, thread, prompt_version):
        self._exec(
            "INSERT INTO memory_signal_captures (source, thread_id, prompt_version, status) "
            "VALUES ('chat', :th, :pv, 'complete')",
            th=thread,
            pv=prompt_version,
        )

    def used_item(self, thread):
        self._exec(
            "INSERT INTO memory_items (id, status, current_revision, provenance) "
            "VALUES ('m1', 'active', 1, 'proposal') ON CONFLICT DO NOTHING"
        )
        self._exec(
            "INSERT INTO memory_item_usage (source, thread_id, item_id, revision, kind) "
            "VALUES ('chat', :th, 'm1', 1, 'delivered')",
            th=thread,
        )


@pytest.fixture
def w(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    world = World(pg_engine_with_schema)
    world.node("theme", "theme")
    world.node("billing", "category", parent="theme")
    world.node("invoices", "topic", parent="billing")
    world.node("refunds", "topic", parent="billing", status="dormant")
    world.run({1: "invoices", 2: "refunds"})
    return world


def _health(level, since=SINCE, until=NOW):
    from src.repositories import session_taxonomy_repo

    return {row["node_id"]: row for row in session_taxonomy_repo().node_health(level=level, since=since, until=until)}


def test_topic_health_counts_window_outcomes_signals_and_attribution(w):
    w.conversation("c1", cluster=1, user="u1")
    w.conversation("c2", cluster=1, user="u1", ok=False, failure="misunderstanding")
    w.conversation("c3", cluster=1, user="u2", ok=False, technical=True, failure="tool_error")
    w.conversation("c4", cluster=1, user="u3", ok=False, failure="misunderstanding", days_ago=45)
    w.conversation("c5", cluster=1, user="u4", ok=False, failure="misunderstanding", probe=True)
    w.conversation("c6", cluster=2, user="u5")
    w.capture("c1", 4)
    w.signal("c1", "knowledge_missing")
    w.signal("c1", "knowledge_missing", withdrawn=True)
    w.signal("c1", "user_taught", prompt_version=3)
    w.signal("c1", "user_stated_self")
    w.signal("c2", "user_corrected", prompt_version=3)
    w.signal("c4", "knowledge_missing")
    w.used_item("c2")

    topics = _health("topic")
    invoices = topics["invoices"]
    assert (invoices["conversations"], invoices["users"], invoices["succeeded"]) == (3, 2, 1)
    assert invoices["success_rate"] == pytest.approx(1 / 3)
    assert (invoices["failures"], invoices["behavioral_failures"], invoices["behavioral_share"]) == (2, 1, 0.5)
    assert invoices["failure_types"] == {"misunderstanding": 1, "tool_error": 1}
    assert invoices["signals"] == {"knowledge_missing": 1, "source_gap": 0, "user_corrected": 1, "user_taught": 0}
    assert invoices["knowledge_missing"] == 1
    assert invoices["signals_per_conversation"]["user_corrected"] == pytest.approx(1 / 3)
    assert (invoices["attributed_conversations"], invoices["attributed_share"]) == (1, pytest.approx(1 / 3))
    assert topics["refunds"]["conversations"] == 1 and topics["refunds"]["signals"]["knowledge_missing"] == 0

    (billing,) = _health("category").values()
    assert (billing["conversations"], billing["users"], billing["succeeded"], billing["failures"]) == (4, 3, 2, 2)
    assert _health("theme")["theme"]["conversations"] == 4


def _unplaced(since=SINCE, until=NOW):
    from src.repositories import session_taxonomy_repo

    return session_taxonomy_repo().unplaced_health(since=since, until=until)


def test_a_topic_without_a_category_counts_as_unplaced_so_every_level_adds_up(w):
    w.node("orphan", "topic")
    w._exec(
        "INSERT INTO session_topics (run_id, topic_id, size, centroid, node_id) "
        "VALUES ('run1', 3, 1, ARRAY[0.0]::real[], 'orphan')"
    )
    w.conversation("c1", cluster=1)
    w.conversation("c2", cluster=3, user="u2", ok=False, failure="misunderstanding")
    w.conversation("c3", cluster=3, user="u3")
    w.conversation("c4", cluster=99, user="u4")
    w.signal("c2", "knowledge_missing")

    topics = _health("topic")
    assert topics["orphan"]["conversations"] == 2
    unplaced = _unplaced()
    assert (unplaced["conversations"], unplaced["users"], unplaced["failures"]) == (2, 2, 1)
    assert unplaced["failure_types"] == {"misunderstanding": 1} and unplaced["knowledge_missing"] == 1
    total = sum(row["conversations"] for row in topics.values())
    for level in ("category", "theme"):
        assert sum(row["conversations"] for row in _health(level).values()) + unplaced["conversations"] == total


def test_an_empty_window_lists_every_live_node_with_no_rates(w):
    w.conversation("c1", cluster=1, days_ago=45)
    topics = _health("topic")
    assert set(topics) == {"invoices", "refunds"}
    for row in topics.values():
        assert (row["conversations"], row["success_rate"], row["behavioral_share"], row["attributed_share"]) == (
            0,
            None,
            None,
            None,
        )
        assert row["failure_types"] == {} and set(row["signals_per_conversation"].values()) == {None}


def test_a_retired_node_is_not_listed_and_its_conversations_are_unplaced(w):
    w.node("old", "topic", parent="billing", status="retired")
    w._exec("UPDATE session_topics SET node_id = 'old' WHERE topic_id = 2")
    w.conversation("c1", cluster=2)
    assert set(_health("topic")) == {"invoices", "refunds"}
    assert _health("category")["billing"]["conversations"] == 0


def test_the_health_route_serves_admins_only_within_its_window_bounds(seeded_app_both, monkeypatch):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("Postgres-only route")
    monkeypatch.setattr("app.api.admin_session_taxonomy_health.hierarchy_enabled", lambda: True)
    from src.db_pg import get_engine

    world = World(get_engine())
    world.node("billing", "category")
    world.node("invoices", "topic", parent="billing")
    world.run({1: "invoices"})
    world.conversation("c1", cluster=1)
    world._exec(
        "UPDATE session_facets SET conversation_start = now() - interval '1 hour', "
        "conversation_end = now() - interval '1 hour'"
    )
    client = seeded_app_both["client"]
    url = "/api/admin/session-analysis/taxonomy/health"

    body = client.get(url, params={"level": "category", "days": 7}, headers=_h(seeded_app_both["admin_token"])).json()
    assert (body["level"], body["days"]) == ("category", 7)
    assert [(n["node_id"], n["conversations"], n["success_rate"]) for n in body["nodes"]] == [("billing", 1, 1.0)]
    assert body["unplaced"]["conversations"] == 0
    assert client.get(url, headers=_h(seeded_app_both["admin_token"])).json()["unplaced"] is None
    assert client.get(url, headers=_h(seeded_app_both["analyst_token"])).status_code == 403
    assert client.get(url, params={"days": 0}, headers=_h(seeded_app_both["admin_token"])).status_code == 422


def _h(token):
    return {"Authorization": f"Bearer {token}"}
