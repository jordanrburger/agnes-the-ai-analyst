from __future__ import annotations

import pytest

from tests.db_pg._memory_delivery_util import memory_world

pytestmark = pytest.mark.pg

STATEMENT = "Bench means the is_bench flag on the assignments table."


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    w.add_domain("md_finance", "finance", "Finance")
    w.add_domain("md_sales", "sales", "Sales")
    w.add_group("Finance", ["fin1"], ["md_finance"])
    w.add_group("Sales", ["sales1"], ["md_sales"])
    return w


def _chat_headers(user_id, chat_id):
    from app.auth.access import mint_session_jwt

    return {"Authorization": f"Bearer {mint_session_jwt(f'{user_id}@example.com', chat_id)}"}


def _knowledge(response):
    assert response.status_code == 200, response.text
    return [r for r in response.json()["results"] if r["type"] == "knowledge"]


def test_search_finds_an_item_in_the_audience_and_hides_it_from_others(world):
    item_id = world.approve(STATEMENT, domains=["md_finance"])
    hits = _knowledge(world.client.get("/api/knowledge/search", params={"q": "bench flag"}, headers=world.headers("fin1")))
    assert [(h["id"], h["revision"]) for h in hits] == [(item_id, 1)]
    assert _knowledge(world.client.get("/api/knowledge/search", params={"q": "bench flag"}, headers=world.headers("sales1"))) == []


def test_a_chat_sandbox_search_records_what_it_retrieved(world):
    from src.repositories import memory_item_usage_repo

    item_id = world.approve(STATEMENT, domains=["md_finance"])
    response = world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=_chat_headers("fin1", "chat-1"))
    assert [h["id"] for h in _knowledge(response)] == [item_id]
    rows = memory_item_usage_repo().list_for_thread("chat", "chat-1")
    assert [(r["kind"], r["item_id"], r["revision"], r["user_id"]) for r in rows] == [("retrieved", item_id, 1, "fin1")]


def test_a_browser_or_pat_search_records_nothing(world):
    from src.repositories import memory_item_usage_repo

    world.approve(STATEMENT, domains=["md_finance"])
    world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=world.headers("fin1"))
    assert memory_item_usage_repo().list_for_thread("chat", "chat-1") == []


def test_a_failing_usage_write_does_not_fail_the_search(world, monkeypatch):
    import src.repositories.memory_item_usage_pg as usage_pg

    world.approve(STATEMENT, domains=["md_finance"])

    def _boom(self, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(usage_pg.MemoryItemUsagePgRepository, "record", _boom)
    response = world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=_chat_headers("fin1", "chat-2"))
    assert len(_knowledge(response)) == 1
