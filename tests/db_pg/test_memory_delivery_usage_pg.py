from __future__ import annotations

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
    w.add_group("Sales", ["both1"], ["md_sales"])
    return w


def _session(chat_id="chat-1", *, agent_id=None, co=False):
    return SimpleNamespace(
        id=chat_id, user_email="both1@example.com", agent_id=agent_id, is_co_session=co, started_at=None
    )


def _rows(chat_id="chat-1"):
    from src.repositories import memory_item_usage_repo

    return [(r["kind"], r["item_id"], r["revision"]) for r in memory_item_usage_repo().list_for_thread("chat", chat_id)]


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
    from app.api.kai import _memory_rule_members

    finance = world.approve("Payroll closes on day three.", domains=["md_finance"])
    owner = world.add_user("both1")
    _memory_rule_members(_session("chat-5"), None, owner)
    _memory_rule_members(_session("chat-5"), None, owner)
    assert _rows("chat-5") == [("delivered", finance, 1)]


def test_a_failed_engine_render_records_nothing(world, monkeypatch):
    import app.chat.memory_rules as memory_rules
    from app.api.kai import _memory_rule_members

    world.approve("Payroll closes on day three.", domains=["md_finance"])
    owner = world.add_user("both1")
    monkeypatch.setattr(memory_rules, "render_memory_rule_files", lambda *a, **k: None)
    assert _memory_rule_members(_session("chat-6"), None, owner) == {}
    assert _rows("chat-6") == []
