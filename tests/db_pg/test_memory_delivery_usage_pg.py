from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from tests.db_pg._memory_delivery_util import memory_world

pytestmark = pytest.mark.pg


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    w.add_domain("md_finance", "finance", "Finance")
    w.add_domain("md_sales", "sales", "Sales")
    w.add_group("Finance", ["both1"], ["md_finance"])
    w.add_group("Sales", ["both1", "sales1"], ["md_sales"])
    return w


def _session(chat_id="chat-1", *, agent_id=None, co=False):
    return SimpleNamespace(
        id=chat_id, user_email="both1@example.com", agent_id=agent_id, is_co_session=co, started_at=None
    )


def _rows(chat_id="chat-1"):
    from src.repositories import memory_item_usage_repo

    return [
        (r["kind"], r["item_id"], r["revision"])
        for r in memory_item_usage_repo().list_for_thread("chat", chat_id, reader=MemoryReader.organisation())
    ]


def test_a_plain_session_records_its_delivered_items_once(world):
    from app.chat.memory_rules import record_session_memory_delivery

    finance = world.approve("Payroll closes on day three.", domains=["md_finance"])
    sales = world.approve("Discounts above eighteen percent need approval.", domains=["md_sales"])
    assert record_session_memory_delivery(_session()) == 2
    assert record_session_memory_delivery(_session()) == 0
    assert sorted(_rows()) == sorted([("delivered", finance, 1), ("delivered", sales, 1)])


def test_a_scoped_agent_session_records_only_its_scope(world, monkeypatch):
    import app.chat.session_identity as identity
    from app.auth.session_principal import AgentPrincipal
    from app.chat.memory_rules import record_session_memory_delivery

    finance = world.approve("Payroll closes on day three.", domains=["md_finance"])
    world.approve("Discounts above eighteen percent need approval.", domains=["md_sales"])
    agent = AgentPrincipal(
        session_id="chat-2",
        agent_id="a1",
        owner_user_id="both1",
        owner_email="both1@example.com",
        intersection={"memory_domain": frozenset({"md_finance"})},
        caller_user_id="both1",
        caller_email="both1@example.com",
    )
    monkeypatch.setattr(identity, "content_principal", lambda session, owner: agent)
    record_session_memory_delivery(_session("chat-2", agent_id="a1"))
    assert _rows("chat-2") == [("delivered", finance, 1)]


def test_a_co_session_and_a_switched_off_instance_record_nothing(world, monkeypatch):
    from app.chat.memory_rules import record_session_memory_delivery

    world.approve("Payroll closes on day three.", domains=["md_finance"])
    assert record_session_memory_delivery(_session("chat-3", co=True)) == 0
    import src.corporate_memory.delivery as delivery

    monkeypatch.setattr(delivery, "get_memory_config", lambda: None)
    assert record_session_memory_delivery(_session("chat-4")) == 0
    assert _rows("chat-3") == [] and _rows("chat-4") == []


def test_the_engine_tarball_records_delivery_and_a_refetch_adds_nothing(world):
    from app.api.kai import _session_memory_members

    finance = world.approve("Payroll closes on day three.", domains=["md_finance"])
    owner = world.add_user("both1")
    _session_memory_members(_session("chat-5"), None, owner)
    _session_memory_members(_session("chat-5"), None, owner)
    assert _rows("chat-5") == [("delivered", finance, 1)]


def test_a_failed_engine_render_records_nothing(world, monkeypatch):
    import app.api.memory as memory_api
    from app.api.kai import _session_memory_members

    world.approve("Payroll closes on day three.", domains=["md_finance"])
    owner = world.add_user("both1")

    def _fail(*a, **k):
        raise RuntimeError("bundle unavailable")

    monkeypatch.setattr(memory_api, "build_agent_bundle", _fail)
    assert _session_memory_members(_session("chat-6"), None, owner) == {}
    assert _rows("chat-6") == []


def _transcript(session_id: str) -> bytes:
    turns = [
        {"type": "user", "sessionId": session_id, "timestamp": "2026-10-14T09:00:00Z", "message": {"content": "hi"}},
        {"type": "assistant", "sessionId": session_id, "message": {"content": [{"type": "text", "text": "hello"}]}},
    ]
    return "\n".join(json.dumps(t) for t in turns).encode()


def _push(world, user_id: str, session_id: str, manifest: list[dict] | None):
    data = {"memory_manifest": json.dumps(manifest)} if manifest is not None else None
    response = world.client.post(
        "/api/upload/sessions",
        files={"file": (f"{session_id}.jsonl", _transcript(session_id))},
        data=data,
        headers=world.headers(user_id),
    )
    assert response.status_code == 200, response.text
    return response.json()


def _analyst_rows(session_id: str):
    from src.repositories import memory_item_usage_repo

    rows = memory_item_usage_repo().list_for_thread("analyst", session_id, reader=MemoryReader.organisation())
    return [(r["kind"], r["item_id"], r["revision"], r["user_id"]) for r in rows]


def test_an_analyst_push_records_the_bundle_its_session_started_with(world):
    finance = world.approve("Payroll closes on day three.", domains=["md_finance"])
    world.add_user("both1")
    body = _push(world, "both1", "sess-a1", [{"id": finance, "revision": 1}, {"id": "no-such-item", "revision": 1}])
    assert body["memory_delivered"] == 1
    assert _analyst_rows("sess-a1") == [("delivered", finance, 1, "both1")]
    assert _push(world, "both1", "sess-a1", [{"id": finance, "revision": 1}])["memory_delivered"] == 0


def test_an_analyst_cannot_claim_delivery_of_an_item_they_cannot_receive(world):
    finance = world.approve("Payroll closes on day three.", domains=["md_finance"])
    sales = world.approve("Discounts above eighteen percent need approval.", domains=["md_sales"])
    world.add_user("sales1")
    body = _push(world, "sales1", "sess-a2", [{"id": finance, "revision": 1}, {"id": sales, "revision": 1}])
    assert body["memory_delivered"] == 1
    assert _analyst_rows("sess-a2") == [("delivered", sales, 1, "sales1")]


def test_an_upload_without_or_with_a_broken_manifest_stores_the_session_and_records_nothing(world):
    world.approve("Payroll closes on day three.", domains=["md_finance"])
    world.add_user("both1")
    assert "memory_delivered" not in _push(world, "both1", "sess-a3", None)
    response = world.client.post(
        "/api/upload/sessions",
        files={"file": ("sess-a4.jsonl", _transcript("sess-a4"))},
        data={"memory_manifest": "{not json"},
        headers=world.headers("both1"),
    )
    assert response.status_code == 200 and response.json()["memory_delivered"] == 0
    odd = b'[1, 2]\n"text"\n' + _transcript("sess-a6")
    response = world.client.post(
        "/api/upload/sessions",
        files={"file": ("sess-a6.jsonl", odd)},
        data={"memory_manifest": "[]"},
        headers=world.headers("both1"),
    )
    assert response.status_code == 200 and response.json()["memory_delivered"] == 0
    assert _analyst_rows("sess-a3") == [] and _analyst_rows("sess-a4") == []


def test_retracting_an_analyst_session_erases_its_memory_usage(world):
    finance = world.approve("Payroll closes on day three.", domains=["md_finance"])
    world.add_user("both1")
    _push(world, "both1", "sess-a5", [{"id": finance, "revision": 1}])
    assert _analyst_rows("sess-a5")
    world.add_user("sales1")
    _push(world, "sales1", "sess-a5", None)
    forged = world.client.delete("/api/upload/sessions/sess-a5.jsonl", headers=world.headers("sales1"))
    assert forged.status_code == 200 and forged.json()["removed"]["memory_usage"] == 0
    assert _analyst_rows("sess-a5")
    response = world.client.delete("/api/upload/sessions/sess-a5.jsonl", headers=world.headers("both1"))
    assert response.status_code == 200, response.text
    assert response.json()["removed"]["memory_usage"] == 1
    assert _analyst_rows("sess-a5") == []


def _answer(*claims: str) -> str:
    block = "\n".join(claims)
    return f"The CRM ID field is detail 38, per the approved note.\n\n```sources\n{block}\n```"


def test_a_paraphrased_answer_from_the_rules_file_cites_the_item_and_records_its_use(world):
    from app.chat.manager import ChatManager
    from app.chat.memory_rules import record_session_memory_delivery
    from app.chat.sources import verdict

    crm = world.approve("Support tickets carry the CRM ID in detail 38.", domains=["md_finance"], title="CRM ID field")
    world.add_user("both1")
    record_session_memory_delivery(_session("chat-7"))
    sources = verdict(_answer(f"memory: {crm}"), []).to_dict()
    manager = SimpleNamespace(_repo=SimpleNamespace(get_session=lambda chat_id: _session(chat_id)))
    live = SimpleNamespace(user_email="both1@example.com", chat_id="chat-7")
    ChatManager._attach_record_sources(manager, live, sources)
    assert sources["claims"] == [{"kind": "memory", "ref": crm, "verified": True, "title": "CRM ID field"}]
    assert sorted(_rows("chat-7")) == [("delivered", crm, 1), ("retrieved", crm, 1)]


def test_a_cited_item_or_decision_the_reader_cannot_see_is_dropped_without_its_title(world, caplog):
    from app.chat.memory_rules import record_session_memory_delivery
    from app.chat.record_sources import attach_record_sources
    from app.chat.sources import verdict

    crm = world.approve("Support tickets carry the CRM ID in detail 38.", domains=["md_finance"], title="CRM ID field")
    world.add_user("both1")
    record_session_memory_delivery(_session("chat-8"))
    stranger = world.add_user("sales1")
    sources = verdict(
        _answer(f"memory: {crm}", "memory: mem_never_delivered", "decision: dec_0123456789abcdef"), []
    ).to_dict()
    assert attach_record_sources(sources, stranger, "chat-8") == []
    assert sources["claims"] == []
    assert "CRM ID field" not in json.dumps(sources)
    assert _rows("chat-8") == [("delivered", crm, 1)]
    owner = world.add_user("both1")
    earlier = verdict(_answer(f"memory: {crm}"), []).to_dict()
    assert attach_record_sources(earlier, owner, "chat-8", as_of=datetime(2000, 1, 1)) == []
    assert earlier["claims"] == []
    assert "resolution failed" not in caplog.text


def test_a_cited_decision_records_its_retrieval_and_an_unverified_one_records_nothing(world):
    from datetime import UTC, timedelta

    from app.chat.manager import ChatManager
    from app.chat.sources import verdict
    from src.repositories import company_decision_usage_repo, company_decisions_repo

    world.add_user("both1")
    decided = datetime.now(UTC)
    company_decisions_repo().insert(
        {
            "id": "dec_00aa11bb22cc33dd",
            "title": "Travel policy",
            "statement": "Economy class for flights under 6 hours.",
            "domain_id": "md_finance",
            "status": "active",
            "decided_by_name": "Head of Finance",
            "decided_at": decided,
        }
    )
    manager = SimpleNamespace(_repo=SimpleNamespace(get_session=lambda chat_id: _session(chat_id)))
    live = SimpleNamespace(user_email="both1@example.com", chat_id="chat-9")
    sources = verdict(_answer("decision: dec_00aa11bb22cc33dd", "decision: dec_ffffffffffffffff"), []).to_dict()
    ChatManager._attach_record_sources(manager, live, sources)
    assert sources["claims"] == [
        {"kind": "decision", "ref": "dec_00aa11bb22cc33dd", "verified": True, "title": "Travel policy"}
    ]
    since = decided - timedelta(minutes=1)
    assert company_decision_usage_repo().retrieved_counts(
        ["dec_00aa11bb22cc33dd", "dec_ffffffffffffffff"], since=since
    ) == {"dec_00aa11bb22cc33dd": 1}
