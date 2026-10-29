from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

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
    hits = _knowledge(
        world.client.get("/api/knowledge/search", params={"q": "bench flag"}, headers=world.headers("fin1"))
    )
    assert [(h["id"], h["revision"]) for h in hits] == [(item_id, 1)]
    assert (
        _knowledge(
            world.client.get("/api/knowledge/search", params={"q": "bench flag"}, headers=world.headers("sales1"))
        )
        == []
    )


def test_a_chat_sandbox_search_records_what_it_retrieved(world):
    from src.repositories import memory_item_usage_repo

    item_id = world.approve(STATEMENT, domains=["md_finance"])
    response = world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=_chat_headers("fin1", "chat-1"))
    assert [h["id"] for h in _knowledge(response)] == [item_id]
    rows = memory_item_usage_repo().list_for_thread("chat", "chat-1", reader=MemoryReader.organisation())
    assert [(r["kind"], r["item_id"], r["revision"], r["user_id"]) for r in rows] == [("retrieved", item_id, 1, "fin1")]


def test_an_analyst_cli_search_records_retrieval_against_its_claude_code_session(world):
    from src.repositories import memory_item_usage_repo

    item_id = world.approve(STATEMENT, domains=["md_finance"])
    params = {"q": "bench", "client_session_id": "sess-cli-1"}
    response = world.client.get("/api/knowledge/search", params=params, headers=world.headers("fin1"))
    assert [h["id"] for h in _knowledge(response)] == [item_id]
    rows = memory_item_usage_repo().list_for_thread("analyst", "sess-cli-1", reader=MemoryReader.organisation())
    assert [(r["kind"], r["item_id"], r["user_id"]) for r in rows] == [("retrieved", item_id, "fin1")]
    bad_params = {"q": "bench", "client_session_id": "../x"}
    assert (
        world.client.get("/api/knowledge/search", params=bad_params, headers=world.headers("fin1")).status_code == 422
    )


def test_an_analyst_session_id_is_bound_to_its_first_user_and_private_marking_erases_it(world):
    from src.repositories import memory_item_usage_repo

    item_id = world.approve(STATEMENT, domains=["md_finance"])
    world.add_group("Finance too", ["fin2"], ["md_finance"])
    params = {"q": "bench", "client_session_id": "sess-cli-2"}
    world.client.get("/api/knowledge/search", params=params, headers=world.headers("fin1"))
    world.client.get("/api/knowledge/search", params=params, headers=world.headers("fin2"))
    rows = memory_item_usage_repo().list_for_thread("analyst", "sess-cli-2", reader=MemoryReader.organisation())
    assert [(r["item_id"], r["user_id"]) for r in rows] == [(item_id, "fin1")]
    assert (
        world.client.delete("/api/upload/sessions/sess-cli-2.jsonl", headers=world.headers("fin2")).status_code == 200
    )
    assert (
        len(memory_item_usage_repo().list_for_thread("analyst", "sess-cli-2", reader=MemoryReader.organisation())) == 1
    )
    response = world.client.delete("/api/upload/sessions/sess-cli-2.jsonl", headers=world.headers("fin1"))
    assert response.json()["removed"]["memory_usage"] == 1
    assert memory_item_usage_repo().list_for_thread("analyst", "sess-cli-2", reader=MemoryReader.organisation()) == []


def test_a_browser_or_pat_search_records_nothing(world):
    import sqlalchemy as sa

    from src.db_pg import get_engine

    item_id = world.approve(STATEMENT, domains=["md_finance"])
    response = world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=world.headers("fin1"))
    assert [h["id"] for h in _knowledge(response)] == [item_id]
    with get_engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM memory_item_usage")).scalar_one() == 0


def test_a_failing_usage_write_does_not_fail_the_search(world, monkeypatch):
    import src.repositories.memory_item_usage_pg as usage_pg

    world.approve(STATEMENT, domains=["md_finance"])

    def _boom(self, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(usage_pg.MemoryItemUsagePgRepository, "record", _boom)
    response = world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=_chat_headers("fin1", "chat-2"))
    assert len(_knowledge(response)) == 1


def test_a_failing_memory_leg_degrades_instead_of_failing_the_search(world, monkeypatch):
    import src.corporate_memory.search as memory_search

    world.approve(STATEMENT, domains=["md_finance"])

    def _boom(*args, **kwargs):
        raise RuntimeError("memory store down")

    monkeypatch.setattr(memory_search, "search_items", _boom)
    response = world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=world.headers("fin1"))
    assert _knowledge(response) == []
    assert response.json()["degraded"] == {"memory": "search_unavailable"}
