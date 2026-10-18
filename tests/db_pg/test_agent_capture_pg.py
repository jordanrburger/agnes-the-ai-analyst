from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.db_pg._schema_replay import migrate_to_head

pytestmark = pytest.mark.pg

REPO_ROOT = Path(__file__).resolve().parents[2]
END = datetime.now(UTC)


@pytest.fixture
def world(pg_engine, monkeypatch, tmp_path):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    from src.repositories import agents_repo, users_repo

    users_repo().create(id="owner", email="owner@example.com", name="Owner")
    users_repo().create(id="caller", email="caller@example.com", name="Caller")
    default = agents_repo().get_or_create_default("owner")
    agents_repo().create(id="agent_named", owner_user_id="owner", name="Pricing analyst", slug="pricing-analyst")
    return {"default": default, "named": agents_repo().get_by_id("agent_named")}


def _store(agent_id, thread, *statements, user_id="caller"):
    from src.corporate_memory.personal_capture import content_hash
    from src.repositories import memory_signals_repo

    rows = [
        {
            "signal_ordinal": ordinal,
            "user_id": user_id,
            "agent_id": agent_id,
            "signal_kind": "user_taught",
            "subject": "s",
            "statement": text,
            "evidence_quote": "the caller said it",
            "evidence_turn_ids": [0],
            "audience_hint": "org-wide",
            "entities": [],
            "pii_findings": [],
            "model": "m",
            "content_hash": content_hash(text),
        }
        for ordinal, text in enumerate(statements)
    ]
    memory_signals_repo().record_agent_signals(
        source="chat", thread_id=thread, conversation_end=END, prompt_version=4, rows=rows
    )


def _agent_rows():
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return conn.execute(
            sa.text("SELECT statement, consumed_at FROM memory_signals WHERE origin = 'agent_capture'")
        ).all()


def _record(agent_id, end=END):
    from src.session_analysis.record import ConversationRecord

    return ConversationRecord(
        source="chat",
        thread_id="t9",
        conversation_start=end,
        conversation_end=end,
        transcript="",
        messages=(),
        turn_count=1,
        message_count=2,
        tool_call_count=0,
        tool_names=(),
        tool_error_count=0,
        last_run_status=None,
        error_types=(),
        explicit_feedback_rating=None,
        total_tokens=0,
        total_cost=None,
        primary_model=None,
        user_id="caller",
        agent_id=agent_id,
    )


def test_an_agents_lessons_wait_in_its_notebook_shared_and_never_name_the_caller(world, monkeypatch):
    import sqlalchemy as sa
    from src.corporate_memory.agent_capture import (
        capturing_agent,
        erase_agent_lessons_from,
        route_agent,
        route_pending_agents,
    )

    from app.api.agents_admin import _record_personal_decline
    from src.corporate_memory import agent_capture
    from src.db_pg import get_engine
    from src.repositories import agent_memories_repo, agents_repo

    named = world["named"]
    _store(named["id"], "t1", "Churn counts accounts with no order in 90 days.", "Revenue excludes test orders.")
    assert route_agent(named["id"]) == {"written": 2, "duplicate": 0, "declined": 0, "refused": 0, "deferred": 0}
    notes = [
        agent_memories_repo().get(n["id"]) for n in agent_memories_repo().list_for_agent(named["id"], status="pending")
    ]
    assert {note["written_by_user_id"] for note in notes} == {"owner"}
    assert all(note["shared_at"] is not None and note["source_session_id"] is None for note in notes)
    assert all(END.date().isoformat() in note["reason"] for note in notes)

    _store(named["id"], "t1", "Churn counts accounts with no order in 90 days.")
    _store(named["id"], "t2", "churn counts accounts with NO order in 90 days.")
    assert route_agent(named["id"])["duplicate"] == 1
    assert len(_agent_rows()) == 2

    dismissed = next(note for note in notes if "Revenue" in note["content"])
    agent_memories_repo().delete(dismissed["id"])
    _record_personal_decline(named["id"], dismissed)
    assert [row.statement for row in _agent_rows()] == ["Churn counts accounts with no order in 90 days."]
    _store(named["id"], "t3", dismissed["content"])
    assert route_agent(named["id"])["declined"] == 1

    agents_repo().update(named["id"], memory_write_mode="off")
    _store(named["id"], "t4", "Margin is revenue minus cost of goods.")
    assert route_agent(named["id"])["refused"] == 1
    assert len(_agent_rows()) == 1

    monkeypatch.setattr(agent_capture, "agent_capture_on", lambda: True)
    monkeypatch.setattr(agent_capture, "_shared_or_memory_off", lambda thread_id: False)
    assert capturing_agent(_record(named["id"]), arrived_at=END) is None
    agents_repo().update(named["id"], memory_write_mode="propose")
    assert capturing_agent(_record(named["id"]), arrived_at=END)["id"] == named["id"]
    assert capturing_agent(_record(world["default"]["id"]), arrived_at=END) is None
    assert capturing_agent(_record(None), arrived_at=END) is None
    assert capturing_agent(_record(named["id"]), arrived_at=END - timedelta(days=15)) is None

    _store(named["id"], "t5", "Gross margin uses list prices.")
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE memory_signals SET created_at = now() - interval '15 days' "
                "WHERE origin = 'agent_capture' AND consumed_at IS NULL"
            )
        )
    monkeypatch.setattr(agent_capture, "agent_capture_on", lambda: False)
    route_pending_agents()
    assert len(_agent_rows()) == 1

    _store(named["id"], "t6", "Bookings count signed orders only.")
    route_agent(named["id"])
    erase_agent_lessons_from("caller")
    assert _agent_rows() == []
    remaining = {n["content"] for n in agent_memories_repo().list_for_agent(named["id"], status="pending")}
    assert remaining == set()


def test_erasing_a_caller_or_deleting_the_agent_removes_what_their_lessons_left(world):
    from src.corporate_memory.agent_capture import erase_lessons_of_agent, route_agent
    from src.repositories import agent_memories_repo, users_repo
    from src.session_purge import purge_user

    named = world["named"]
    _store(named["id"], "chat-from-caller", "Churn counts accounts with no order in 90 days.")
    route_agent(named["id"])
    assert len(agent_memories_repo().list_for_agent(named["id"], status="pending")) == 1
    purge_user("caller", "caller@example.com", ["chat-from-caller"])
    assert agent_memories_repo().list_for_agent(named["id"], status="pending") == []
    assert _agent_rows() == []

    users_repo().delete("caller")
    _store(named["id"], "chat-from-caller", "Bookings count signed orders only.")
    assert route_agent(named["id"])["written"] == 0
    assert agent_memories_repo().list_for_agent(named["id"], status="pending") == []
    assert _agent_rows() == []

    _store(named["id"], "chat-two", "Revenue excludes test orders.", user_id="owner")
    erase_lessons_of_agent(named["id"])
    assert _agent_rows() == []


def test_a_slack_channel_thread_teaches_the_agent_nothing(world, monkeypatch):
    import dataclasses

    import src.corporate_memory.agent_capture as agent_capture
    from app.chat.types import Surface
    from src.corporate_memory.agent_capture import capturing_agent
    from src.repositories import chat_session_repo

    monkeypatch.setattr(agent_capture, "agent_capture_on", lambda: True)
    named = world["named"]
    private = chat_session_repo().create_session(
        user_email="caller@example.com", surface=Surface.WEB, agent_id=named["id"]
    )
    channel = chat_session_repo().create_session(
        user_email="caller@example.com",
        surface=Surface.SLACK_THREAD,
        slack_channel_id="C1",
        slack_thread_ts="1.0",
        agent_id=named["id"],
    )
    record = _record(named["id"])
    assert capturing_agent(dataclasses.replace(record, thread_id=private.id), arrived_at=END)["id"] == named["id"]
    assert capturing_agent(dataclasses.replace(record, thread_id=channel.id), arrived_at=END) is None
