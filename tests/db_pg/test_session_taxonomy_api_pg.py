from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.db_pg.test_session_taxonomy_naming_pg import NOW, ScriptedLLM, _seed

ROOT = "/api/admin/session-analysis/taxonomy"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch, tmp_path):
    if state_backend != "pg":
        pytest.skip("the Conversation Taxonomy is Postgres-only")
    static = tmp_path / "config"
    static.mkdir()
    (static / "instance.yaml").write_text(
        yaml.safe_dump({"instance": {"name": "Test"}, "session_analysis": {"enabled": True}})
    )
    monkeypatch.setenv("CONFIG_DIR", str(static))
    from config import loader

    monkeypatch.setattr(loader, "CONFIG_DIR", Path(static))
    from app.instance_config import reset_cache

    reset_cache()
    monkeypatch.setattr("app.api.admin_session_taxonomy_health.hierarchy_enabled", lambda: True)
    from app.worker.kinds_session_taxonomy import run_name

    run_id = _seed(embedded=True)
    run_name({"run_id": run_id}, extractor_factory=lambda policy: ScriptedLLM())
    return seeded_app_both


def _nodes(client, token, level):
    tree = client.get(ROOT, headers=_auth(token)).json()
    return [n for n in tree["nodes"] if n["level"] == level]


def test_an_admin_reads_and_curates_the_taxonomy_and_every_edit_is_an_event(world, monkeypatch):
    from app.api.admin_session_taxonomy_health import window_since

    monkeypatch.setattr("app.api.admin_session_taxonomy.window_since", lambda days: window_since(days, NOW))
    client, admin = world["client"], _auth(world["admin_token"])

    tree = client.get(ROOT, headers=admin).json()
    assert tree["placement"] == {"placed": 6, "unplaced": 0, "probe": 0}
    (category,) = _nodes(client, world["admin_token"], "category")
    assert category["conversations"] == 6 and category["health"]["conversations"] == 6
    topic = next(n for n in tree["nodes"] if n["level"] == "topic")

    detail = client.get(f"{ROOT}/nodes/{topic['id']}", params={"limit": 2}, headers=admin).json()
    assert [p["level"] for p in detail["path"]] == ["theme", "category"]
    assert detail["conversations_total"] == 3 and len(detail["conversations"]) == 2

    renamed = client.post(
        f"{ROOT}/nodes/{topic['id']}/rename", json={"name": "  Chasing\nlate invoices "}, headers=admin
    )
    assert renamed.status_code == 200
    assert renamed.json()["node"]["name"] == "Chasing late invoices" and renamed.json()["node"]["name_pinned"]

    retired = client.post(f"{ROOT}/nodes/{topic['id']}/retire", headers=admin).json()["node"]
    assert retired["status"] == "retired"
    assert client.get(ROOT, headers=admin).json()["placement"]["unplaced"] == 3

    events = client.get(f"{ROOT}/events", params={"kind": ["renamed", "retired"]}, headers=admin).json()["events"]
    assert {e["kind"] for e in events if e["actor_user_id"] == "admin1"} == {"renamed", "retired"}
    move = client.post(f"{ROOT}/nodes/{topic['id']}/move", json={"parent_id": category["id"]}, headers=admin)
    assert move.status_code == 409


def test_a_non_admin_cannot_read_or_edit_the_taxonomy(world):
    client, analyst = world["client"], _auth(world["analyst_token"])
    topic = _nodes(client, world["admin_token"], "topic")[0]

    assert client.get(ROOT, headers=analyst).status_code == 403
    assert client.post(f"{ROOT}/nodes/{topic['id']}/rename", json={"name": "x"}, headers=analyst).status_code == 403


def test_edits_refuse_a_wrong_level_and_merge_moves_children_to_the_survivor(world):
    client, token = world["client"], world["admin_token"]
    admin = _auth(token)
    first, second = _nodes(client, token, "topic")
    (category,) = _nodes(client, token, "category")

    assert (
        client.post(f"{ROOT}/nodes/{first['id']}/move", json={"parent_id": second["id"]}, headers=admin).status_code
        == 422
    )
    assert (
        client.post(f"{ROOT}/nodes/{first['id']}/merge", json={"into_id": category["id"]}, headers=admin).status_code
        == 422
    )
    assert client.post(f"{ROOT}/nodes/missing/retire", headers=admin).status_code == 404

    merged = client.post(f"{ROOT}/nodes/{first['id']}/merge", json={"into_id": second["id"]}, headers=admin).json()
    assert merged["node"]["status"] == "merged" and merged["node"]["merged_into_id"] == second["id"]
    survivor = client.get(f"{ROOT}/nodes/{second['id']}", headers=admin).json()
    assert survivor["node"]["conversations"] == 6

    client.post(f"{ROOT}/nodes/{category['id']}/retire", headers=admin)
    tree = client.get(ROOT, headers=admin).json()
    assert tree["placement"] == {"placed": 0, "unplaced": 6, "probe": 0}
    assert next(n for n in tree["nodes"] if n["id"] == second["id"])["parent_id"] is None


class RegroupingLLM:
    model = "scripted-model"

    def __init__(self) -> None:
        self.refs: list[str] = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        import re

        self.refs = re.findall(r'"ref": "(t\d+)"', prompt)
        return {
            "themes": [{"key": "N", "name": "Sales planning", "description": "Pipeline work."}],
            "categories": [{"key": "F", "name": "Forecast reviews", "description": "Forecasts.", "theme": "N"}],
            "assignments": [{"topic": ref, "category": "F"} for ref in self.refs],
        }


def test_rebuild_regroups_unpinned_topics_and_holds_pinned_ones_in_place(world):
    from app.worker.kinds_session_taxonomy import run_name
    from src.repositories import jobs_repo

    client, token = world["client"], world["admin_token"]
    admin = _auth(token)
    (old_category,) = _nodes(client, token, "category")
    pinned, loose = _nodes(client, token, "topic")
    client.post(f"{ROOT}/nodes/{pinned['id']}/rename", json={"name": "Pinned topic"}, headers=admin)

    assert client.post(f"{ROOT}/rebuilds", headers=admin).json() == {"status": "enqueued", "reason": None}
    job = next(j for j in jobs_repo().list(kind="session-taxonomy-name", limit=10) if j["payload_json"].get("mode"))
    llm = RegroupingLLM()
    result = run_name(job["payload_json"], extractor_factory=lambda policy: llm)

    assert llm.refs == ["t1"] and result["mode"] == "rebuild" and result["moved"] == 1
    categories = {n["name"]: n for n in _nodes(client, token, "category")}
    assert set(categories) == {old_category["name"], "Forecast reviews"}
    topics = {n["id"]: n for n in _nodes(client, token, "topic")}
    assert topics[pinned["id"]]["parent_id"] == old_category["id"]
    assert topics[loose["id"]]["parent_id"] == categories["Forecast reviews"]["id"]
    moved = client.get(f"{ROOT}/events", params={"kind": "moved", "node_id": loose["id"]}, headers=admin).json()
    assert moved["events"][0]["actor_user_id"] == "admin1"


def test_the_agent_tool_never_returns_one_persons_conversation_text(world, monkeypatch):
    import asyncio

    import httpx

    import app.api.mcp_http as mcp_mod
    from tests.db_pg.test_session_taxonomy_naming_pg import GROUPS, _vec

    _seed(embedded=True, run_id="run-2", groups={**GROUPS, 3: ("refund requests", _vec(0.5, 0.5, 0.7))})
    client, admin = world["client"], _auth(world["admin_token"])
    raw = client.get(ROOT, headers=admin).json()["nodes"]
    assert "refund requests" in {n["name"] for n in raw}
    named = next(n for n in raw if n["level"] == "topic" and n["named_at"])
    client.post(f"{ROOT}/nodes/{named['id']}/rename", json={"name": "Chasing invoices", "description": "D."}, headers=admin)
    app, real_client = world["client"].app, httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: real_client(transport=httpx.ASGITransport(app=app), base_url="http://t")
    )

    def call(**kwargs):
        token = mcp_mod._current_token.set(world["admin_token"])
        try:
            return asyncio.run(mcp_mod.admin_session_taxonomy(**kwargs))
        finally:
            mcp_mod._current_token.reset(token)

    tree = call(events_since="2000-01-01")
    unnamed = [n for n in tree["nodes"] if n["level"] == "topic" and n["name"] is None]
    assert len(unnamed) == 1 and "refund requests" not in repr(tree)
    payloads = [e[side] or {} for e in tree["events"] for side in ("before", "after")]
    assert any(e["kind"] == "renamed" and e["actor_user_id"] == "admin1" for e in tree["events"])
    assert payloads and not any({"name", "description"} & set(p) for p in payloads)
    topic = next(n for n in tree["nodes"] if n["level"] == "topic" and n["name"])
    detail = call(node_id=topic["id"])
    assert "conversations" not in detail and detail["conversations_total"] == 3
    assert "late invoices" not in repr(detail) and "pipeline forecast" not in repr(detail)
    assert [n["level"] for n in detail["path"]] == ["theme", "category"]


def test_a_rebuild_respects_pins_and_retirements_made_while_it_ran(world):
    from datetime import UTC, datetime

    from src.repositories import session_taxonomy_repo

    client, token = world["client"], world["admin_token"]
    (category,) = _nodes(client, token, "category")
    (theme,) = _nodes(client, token, "theme")
    pinned, loose = _nodes(client, token, "topic")
    client.post(f"{ROOT}/nodes/{pinned['id']}/rename", json={"name": "Pinned topic"}, headers=_auth(token))
    client.post(f"{ROOT}/nodes/{theme['id']}/retire", headers=_auth(token))

    applied = session_taxonomy_repo().apply_rebuild(
        run_id="run-1",
        now=datetime.now(UTC),
        actor_user_id="admin1",
        new_nodes=[{"id": "new-cat", "level": "category", "name": "New", "description": "", "parent_id": theme["id"]}],
        created_events=[{"kind": "created", "node_id": "new-cat", "after": {"level": "category"}}],
        moves=[(pinned["id"], category["id"], "new-cat"), (loose["id"], category["id"], "new-cat")],
        retirements=[category["id"]],
    )

    assert applied["moved"] == 1 and applied["retired_categories"] == 0
    parents = {n["id"]: n["parent_id"] for n in _nodes(client, token, "topic")}
    assert parents == {pinned["id"]: category["id"], loose["id"]: "new-cat"}
    assert session_taxonomy_repo().node("new-cat")["node"]["parent_id"] is None


def test_a_theme_counts_the_same_window_in_the_tree_and_the_summary(world):
    from sqlalchemy import text

    from src.db_pg import get_engine

    client, admin = world["client"], _auth(world["admin_token"])
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE session_facets SET conversation_start = now() - interval '1 hour', "
                "conversation_end = now() - interval '1 hour'"
            )
        )
        conn.execute(
            text(
                "UPDATE session_facets SET conversation_start = now() - interval '40 days' "
                "WHERE thread_id IN ('t1-0', 't2-0')"
            )
        )

    (theme,) = [n for n in client.get(ROOT, headers=admin).json()["nodes"] if n["level"] == "theme"]
    summary = client.get("/api/admin/session-analysis/summary", params={"days": 30}, headers=admin).json()
    (row,) = [r for r in summary["by_theme"] if r["theme_id"] == theme["id"]]

    listed = client.get(
        "/api/admin/session-analysis/facets", params={"theme": theme["id"], "days": 30}, headers=admin
    ).json()

    assert theme["conversations"] == 6
    assert theme["health"]["conversations"] == row["total"] == listed["total"] == 4


FACETS = "/api/admin/session-analysis/facets"


def test_q_finds_conversations_by_every_word_of_their_label_or_summary(world, monkeypatch):
    import app.api.admin_session_taxonomy_health as gate

    client, admin = world["client"], _auth(world["admin_token"])
    monkeypatch.setattr(gate, "hierarchy_enabled", lambda: False)
    assert client.get(FACETS, params={"q": "late"}, headers=admin).status_code == 404

    monkeypatch.setattr(gate, "hierarchy_enabled", lambda: True)
    page = client.get(FACETS, params={"q": "QUESTION Late"}, headers=admin).json()
    assert page["total"] == 3 and {row["task_label"] for row in page["rows"]} == {"late invoices"}
    assert client.get(FACETS, params={"q": "late forecast"}, headers=admin).json()["total"] == 0


def test_facets_filter_by_memory_signal_and_by_a_memory_item_reaching_the_conversation(world):
    from src.db_pg import get_engine
    from tests.db_pg.test_session_taxonomy_health_pg import World

    client, admin = world["client"], _auth(world["admin_token"])
    threads = [row["thread_id"] for row in client.get(FACETS, headers=admin).json()["rows"]]
    w = World(get_engine())
    w.signal(threads[0], "knowledge_missing")
    w.signal(threads[1], "user_taught")
    w.signal(threads[2], "knowledge_missing", withdrawn=True)
    w.used_item(threads[3])

    only = client.get(FACETS, params={"signal": "knowledge_missing"}, headers=admin).json()
    assert only["total"] == 1 and only["rows"][0]["thread_id"] == threads[0]
    reached = client.get(FACETS, params={"memory_reached": "true"}, headers=admin).json()
    assert reached["total"] == 1 and reached["rows"][0]["thread_id"] == threads[3]
    assert client.get(FACETS, params={"signal": "nonsense"}, headers=admin).status_code == 422


def test_q_reads_like_wildcards_as_plain_text(world):
    client, admin = world["client"], _auth(world["admin_token"])
    assert client.get(FACETS, params={"q": "%"}, headers=admin).json()["total"] == 0
    assert client.get(FACETS, params={"q": "late_invoices"}, headers=admin).json()["total"] == 0


def test_theme_topic_and_trend_follow_the_taxonomy(world):
    client, admin = world["client"], _auth(world["admin_token"])
    tree = client.get(ROOT, params={"trend": "true"}, headers=admin).json()
    topic = next(n for n in tree["nodes"] if n["level"] == "topic")
    (theme,) = [n for n in tree["nodes"] if n["level"] == "theme"]

    assert [len(n["trend"]) for n in tree["nodes"]] == [4] * len(tree["nodes"])
    assert client.get(FACETS, params={"topic": topic["id"]}, headers=admin).json()["total"] == 3
    assert client.get(FACETS, params={"theme": theme["id"]}, headers=admin).json()["total"] == 6
