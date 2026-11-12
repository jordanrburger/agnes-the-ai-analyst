from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from tests.db_pg.test_session_taxonomy_health_pg import World

ROOT = "/api/admin/session-analysis/taxonomy/findings"
NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(seeded_app_both, monkeypatch, tmp_path):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("Topic Findings are Postgres-only")
    static = tmp_path / "config"
    static.mkdir()
    findings = {
        "enabled": True,
        "low_success_min_conversations": 3,
        "low_success_min_users": 2,
        "missing_knowledge_min_users": 1,
    }
    (static / "instance.yaml").write_text(
        yaml.safe_dump({"instance": {"name": "Test"}, "session_analysis": {"enabled": True, "findings": findings}})
    )
    monkeypatch.setenv("CONFIG_DIR", str(static))
    from config import loader

    monkeypatch.setattr(loader, "CONFIG_DIR", Path(static))
    from app.instance_config import reset_cache
    from src.db_pg import get_engine

    reset_cache()
    monkeypatch.setattr("app.api.admin_session_taxonomy_health.hierarchy_enabled", lambda: True)
    w = World(get_engine())
    w.node("theme", "theme")
    w.node("billing", "category", parent="theme")
    w.node("invoices", "topic", parent="billing")
    w.node("forecasts", "topic", parent="billing")
    w.run({1: "invoices", 2: "forecasts"})
    for i, user in enumerate(["u1", "u2", "u3"]):
        w.conversation(f"inv{i}", cluster=1, user=user, ok=False, failure="misunderstanding")
    for i in range(12):
        w.conversation(f"fc{i}", cluster=2, user=f"u{i}")
    for thread in ("inv0", "inv1", "inv2"):
        w.signal(thread, "knowledge_missing")
    return seeded_app_both


def _run(now=NOW):
    from app.worker.kinds_session_topic_findings import run

    return run(now=now)


def test_the_job_flags_a_failing_topic_and_an_admin_reads_and_dismisses_it(world):
    client, admin = world["client"], _auth(world["admin_token"])

    assert _run() == {
        "status": "ok",
        "baseline_conversations": 15,
        "opened": 2,
        "held": 0,
        "resolved": 0,
    }
    body = client.get(ROOT, params={"level": "topic"}, headers=admin).json()
    by_kind = {f["kind"]: f for f in body["findings"]}
    assert set(by_kind) == {"low_success", "recurring_missing_knowledge"}
    low = by_kind["low_success"]
    assert (low["node_id"], low["status"], low["node_name"]) == ("invoices", "open", "invoices")
    assert low["metrics"]["success_rate"] == 0.0 and low["metrics"]["instance_success_rate"] == 0.8
    assert sorted(low["evidence"]) == ["chat/inv0", "chat/inv1", "chat/inv2"]
    assert body["availability"] == {"available": True, "reason": None}

    from src.db_pg import get_engine

    w = World(get_engine())
    w.conversation("inv9", cluster=1, user="u9", ok=False, failure="misunderstanding", days_ago=0)
    assert _run(NOW + timedelta(days=1))["held"] == 2
    held = next(f for f in client.get(ROOT, headers=admin).json()["findings"] if f["id"] == low["id"])
    assert (held["metrics"], held["evidence"]) == (low["metrics"], low["evidence"])
    assert held["window_end"] > low["window_end"]
    dismissed = client.post(f"{ROOT}/{low['id']}/dismiss", headers=admin)
    assert dismissed.status_code == 200 and dismissed.json()["dismissed_by"] == "admin1"
    assert client.post(f"{ROOT}/{low['id']}/dismiss", headers=admin).status_code == 409
    assert client.post(f"{ROOT}/missing/dismiss", headers=admin).status_code == 404

    later = _run(NOW + timedelta(days=60))
    assert (later["opened"], later["resolved"]) == (0, 1)
    statuses = {f["kind"]: f["status"] for f in client.get(ROOT, headers=admin).json()["findings"]}
    assert statuses == {"low_success": "dismissed", "recurring_missing_knowledge": "resolved"}


def test_a_category_finding_that_repeats_its_topic_is_not_kept(world):
    from src.db_pg import get_engine
    from src.repositories import session_topic_findings_repo

    client, admin = world["client"], _auth(world["admin_token"])
    repo = session_topic_findings_repo()
    window = {"window_start": NOW - timedelta(days=30), "window_end": NOW, "metrics": {}, "evidence": [], "now": NOW}
    double = repo.open(node_id="billing", kind="recurring_missing_knowledge", **window)
    assert _run()["resolved"] == 1
    assert repo.get(double)["status"] == "resolved"

    categories = client.get(ROOT, params={"level": "category", "status": ["open"]}, headers=admin).json()
    assert categories["findings"] == []

    w = World(get_engine())
    w.ordinal = 10
    w.conversation("fc-extra", cluster=2, user="u4", days_ago=0)
    w.signal("fc-extra", "knowledge_missing")
    apart = _run(NOW + timedelta(days=1))
    assert apart["opened"] == 1
    opened = client.get(ROOT, params={"level": "category", "status": ["open"]}, headers=admin).json()["findings"]
    assert [(f["node_id"], f["kind"]) for f in opened] == [("billing", "recurring_missing_knowledge")]


def test_a_non_admin_cannot_read_or_dismiss_findings_and_nobody_can_while_off(world, monkeypatch):
    client, analyst = world["client"], _auth(world["analyst_token"])
    _run()
    finding_id = client.get(ROOT, headers=_auth(world["admin_token"])).json()["findings"][0]["id"]

    assert client.get(ROOT, headers=analyst).status_code == 403
    assert client.post(f"{ROOT}/{finding_id}/dismiss", headers=analyst).status_code == 403

    monkeypatch.setattr("app.api.admin_session_taxonomy_findings.switch_value", lambda name: False)
    assert client.get(ROOT, headers=_auth(world["admin_token"])).status_code == 404
    assert client.post(f"{ROOT}/{finding_id}/dismiss", headers=_auth(world["admin_token"])).status_code == 404


def test_the_agent_tool_returns_findings_without_the_conversations_behind_them(world, monkeypatch):
    import httpx

    import app.api.mcp_http as mcp_mod

    _run()
    app, real_client = world["client"].app, httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: real_client(transport=httpx.ASGITransport(app=app), base_url="http://t")
    )
    token = mcp_mod._current_token.set(world["admin_token"])
    try:
        result = asyncio.run(mcp_mod.admin_session_taxonomy(findings=True))
    finally:
        mcp_mod._current_token.reset(token)

    findings = result["findings"]
    assert {f["kind"] for f in findings["open"]} == {"low_success", "recurring_missing_knowledge"}
    assert findings["counts"]["open"] == {"low_success": 1, "recurring_missing_knowledge": 1}
    assert {(f["level"], f["node_id"]) for f in findings["open"]} == {("topic", "invoices")}
    text = repr(result)
    leaked = ("inv0", "inv1", "inv2", "fc0", "evidence", "metrics", "u1")
    assert not any(re.search(rf"(?<![0-9a-f]){key}(?![0-9a-f])", text) for key in leaked)


@pytest.fixture
def agent_world(seeded_app_both, monkeypatch, tmp_path):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("Topic Findings are Postgres-only")
    static = tmp_path / "config"
    static.mkdir()
    config = {
        "instance": {"name": "Test"},
        "features": {"agent_instruction_proposals": True},
        "session_analysis": {
            "enabled": True,
            "findings": {"enabled": True, "agent": {"min_conversations": 3}},
        },
    }
    (static / "instance.yaml").write_text(yaml.safe_dump(config))
    monkeypatch.setenv("CONFIG_DIR", str(static))
    from config import loader

    monkeypatch.setattr(loader, "CONFIG_DIR", Path(static))
    from app.instance_config import reset_cache
    from src.db_pg import get_engine

    reset_cache()
    engine = get_engine()
    w = World(engine)
    w.node("theme", "theme")
    w.node("billing", "category", parent="theme")
    w.node("invoices", "topic", parent="billing")
    w.node("forecasts", "topic", parent="billing")
    w.node("solo", "topic", parent="billing")
    w.run({1: "invoices", 2: "forecasts", 3: "solo"})
    w._exec("INSERT INTO agents (id, owner_user_id, name, slug) VALUES ('helper', 'admin1', 'Helper', 'helper')")

    def conversation(thread, *, cluster, user, ok=True, failure=None, agent=None, session=None, days_ago=2):
        w.conversation(thread, cluster=cluster, user=user, ok=ok, failure=failure, days_ago=days_ago)
        w._exec("UPDATE session_facets SET agent_id = :a WHERE thread_id = :t", a=agent, t=thread)
        if session == "deleted":
            return
        flags = {"private_since": None, "memory_off": False, "is_co_session": False, "channel_thread_id": None}
        flags.update(session or {})
        w._exec(
            "INSERT INTO chat_sessions (id, user_email, surface, private_since, memory_off, is_co_session, "
            "channel_thread_id) VALUES (:t, :e, 'web', :private_since, :memory_off, :is_co_session, :channel_thread_id)",
            t=thread,
            e=f"{user}@example.com",
            **flags,
        )

    for i in range(8):
        conversation(f"o_inv{i}", cluster=1, user=f"o{i}")
        conversation(f"o_fc{i}", cluster=2, user=f"o{i}")
    for person in ("a1", "a2", "a3"):
        conversation(f"h_inv_{person}", cluster=1, user=person, ok=False, failure="misunderstanding", agent="helper")
        conversation(f"h_fc_{person}", cluster=2, user=person, ok=False, failure="quality_issue", agent="helper")
    hidden = {
        "h_private": {"private_since": NOW},
        "h_memory_off": {"memory_off": True},
        "h_co_session": {"is_co_session": True},
        "h_channel": {"channel_thread_id": "C1:1"},
        "h_session_gone": "deleted",
    }
    conversation("h_solo", cluster=3, user="a1", ok=False, failure="misunderstanding", agent="helper")
    w._exec(
        "INSERT INTO improvement_proposals (id, action, status, subject, payload) "
        "VALUES ('mem_solo', 'create', 'drafted', 's', '{}'::jsonb)"
    )
    w._exec(
        "INSERT INTO improvement_proposal_evidence (id, proposal_id, evidence_kind, evidence_key, source, thread_id) "
        "VALUES ('ev_solo', 'mem_solo', 'signal', 'k_solo', 'chat', 'h_solo')"
    )
    for thread, session in hidden.items():
        conversation(
            thread, cluster=1, user="a4", ok=False, failure="misunderstanding", agent="helper", session=session
        )
    return seeded_app_both, w


def test_an_agent_finding_leaves_out_private_conversations_and_waits_for_a_proposal_on_its_evidence(
    agent_world, monkeypatch
):
    world, w = agent_world
    client, admin = world["client"], _auth(world["admin_token"])

    assert _run()["agents"] == {"opened": 1, "held": 0, "resolved": 0, "qualified": 1}
    body = client.get(ROOT, params={"level": "agent"}, headers=admin).json()
    (finding,) = body["findings"]
    assert (finding["agent_id"], finding["agent_name"], finding["node_id"], finding["level"]) == (
        "helper",
        "Helper",
        None,
        "agent",
    )
    assert finding["metrics"]["conversations"] == 6 and finding["metrics"]["failure_people"] == 3
    assert sorted(finding["evidence"]) == sorted(
        f"chat/h_{topic}_{person}" for topic in ("inv", "fc") for person in ("a1", "a2", "a3")
    )
    assert finding["qualification"]["qualifies"] is True
    assert finding["qualification"]["instructions"] == "inline"

    w._exec(
        "INSERT INTO improvement_proposals (id, action, status, subject, payload) "
        "VALUES ('mem1', 'create', 'drafted', 's', '{}'::jsonb)"
    )
    w._exec(
        "INSERT INTO improvement_proposal_evidence (id, proposal_id, evidence_kind, evidence_key, source, thread_id) "
        "VALUES ('ev1', 'mem1', 'signal', 'k1', 'chat', 'h_fc_a2')"
    )
    for i in range(4):
        conversation_by_a5 = f"h_a5_{i}"
        w.conversation(conversation_by_a5, cluster=2, user="a5", ok=False, failure="quality_issue", days_ago=1)
        w._exec("UPDATE session_facets SET agent_id = 'helper' WHERE thread_id = :t", t=conversation_by_a5)
        w._exec("INSERT INTO chat_sessions (id, user_email, surface) VALUES (:t, 'a5@x', 'web')", t=conversation_by_a5)
    _run(NOW + timedelta(days=1))
    held = client.get(ROOT, params={"agent_id": "helper"}, headers=admin).json()["findings"][0]
    assert held["metrics"] == finding["metrics"]
    assert held["qualification"]["qualifies"] is False
    assert held["qualification"]["waiting_on"] == ["mem1"]
    assert held["qualification"]["rules"]["many_people"] is False

    monkeypatch.setattr("app.api.admin_session_taxonomy_findings.agent_findings_on", lambda: False)
    assert client.get(ROOT, params={"level": "agent"}, headers=admin).json()["findings"] == []
    assert client.post(f"{ROOT}/{finding['id']}/dismiss", headers=admin).status_code == 404


def test_a_conversation_made_private_after_analysis_is_neither_counted_nor_keyed(world):
    from src.db_pg import get_engine
    from src.repositories import session_taxonomy_repo

    w = World(get_engine())
    w.conversation("inv_private", cluster=1, user="u9", ok=False, failure="misunderstanding")
    w._exec(
        "INSERT INTO chat_sessions (id, user_email, surface, private_since) VALUES ('inv_private', 'u9@x', 'web', :t)",
        t=NOW,
    )
    client, admin = world["client"], _auth(world["admin_token"])

    assert _run()["baseline_conversations"] == 15
    low = next(
        f
        for f in client.get(ROOT, params={"level": "topic"}, headers=admin).json()["findings"]
        if f["kind"] == "low_success"
    )
    assert "chat/inv_private" not in low["evidence"] and low["metrics"]["conversations"] == 3

    taxonomy = session_taxonomy_repo()
    health = {
        row["node_id"]: row for row in taxonomy.node_health(level="topic", since=NOW - timedelta(days=30), until=NOW)
    }
    assert (health["invoices"]["conversations"], health["invoices"]["users"]) == (3, 3)
    tree = taxonomy.tree()
    counts = {node["id"]: node["conversations"] for node in tree["nodes"]}
    assert counts["invoices"] == 3 and counts["billing"] == counts["invoices"] + counts["forecasts"] == 15
    assert tree["placement"]["placed"] == counts["theme"] == 15
    keys, total = taxonomy.node_conversations("invoices", limit=50)
    assert total == 3 and "inv_private" not in {row["thread_id"] for row in keys}

    w._exec("INSERT INTO chat_sessions (id, user_email, surface) VALUES ('inv0', 'u1@x', 'web')")
    w._exec("UPDATE chat_sessions SET private_since = :t WHERE id = 'inv0'", t=NOW)
    later = next(
        f for f in client.get(ROOT, params={"level": "topic"}, headers=admin).json()["findings"] if f["id"] == low["id"]
    )
    assert "chat/inv0" in low["evidence"] and "chat/inv0" not in later["evidence"]


def test_a_conversation_made_private_reaches_no_other_session_analysis_or_memory_read(world, monkeypatch):
    from src.corporate_memory.scope import MemoryReader
    from src.db_pg import get_engine
    from src.repositories import memory_open_questions_repo, session_facets_repo, session_topics_repo

    w = World(get_engine())
    w.ordinal = 100
    w.conversation("inv_private", cluster=1, user="u9", ok=False, failure="misunderstanding")
    w.signal("inv_private", "knowledge_missing")
    w._exec(
        "INSERT INTO chat_sessions (id, user_email, surface, private_since) VALUES ('inv_private', 'u9@x', 'web', :t)",
        t=NOW,
    )
    facets, topics = session_facets_repo(), session_topics_repo()
    listing = {"source": None, "category": None, "succeeded": None}

    assert "inv_private" not in {r["thread_id"] for r in facets.list_facets(**listing, limit=100, offset=0)}
    assert facets.count_facets(**listing) == 15
    assert facets.summary(None, None)["total"] == 15
    assert facets.outcomes_for([("chat", "inv_private")]) == {}
    since = NOW - timedelta(days=30)
    assert "inv_private" not in {r["thread_id"] for r in facets.failing_conversations(["misunderstanding"], since)}
    assert "inv_private" not in {r["thread_id"] for r in topics.sample_conversations("run1", 1, 50)}
    assert topics.topic_source_breakdown("run1", visible_only=True)[1] == {"chat": 3}
    assert topics.topic_source_breakdown("run1")[1] == {"chat": 4}

    (question,) = memory_open_questions_repo().questions(prompt_version=4, reader=MemoryReader.organisation())
    assert question["conversations"] == 3
    assert "inv_private" not in {s["thread_id"] for s in question["samples"]}
    assert facets.get("chat", "inv_private") is None

    import app.api.admin_session_analysis as api

    for gate in ("clustering_available", "embedding_capability"):
        monkeypatch.setattr(api, gate, lambda: True)
    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "last_degradation_from_jobs", lambda: None)
    w._exec(
        "UPDATE session_topics SET medoid_source = 'chat', medoid_thread_id = 'inv_private', "
        "provisional_name = 'a private label' WHERE run_id = 'run1' AND topic_id = 1"
    )
    client, admin = world["client"], _auth(world["admin_token"])
    page = client.get("/api/admin/session-analysis/topics", headers=admin).json()
    shown = next(t for t in page["topics"] if t["topic_id"] == 1)
    assert (shown["size"], shown["medoid_thread_id"], shown["provisional_name"]) == (3, None, None)
    assert page["drift"]["total"] == 15
    members = client.get("/api/admin/session-analysis/topics/1", headers=admin).json()["conversations"]
    assert "inv_private" not in {m["thread_id"] for m in members} and not any(m["is_medoid"] for m in members)

    from app.worker.kinds_session_taxonomy import _name_topic

    def never(**_kwargs):
        raise AssertionError("named a Topic from no visible conversations")

    skipped: list[str] = []
    namer = SimpleNamespace(call=never, bump=lambda key, by=1: skipped.append(key))
    topic = {"node_id": "invoices", "drifted": False, "name": None, "description": None}
    assert _name_topic(namer, [], None, topic, [], with_category=False) is None
    assert skipped == ["no_visible_samples"]
