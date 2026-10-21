from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests._wait import wait_until

pytestmark = pytest.mark.pg_only

REPO_ROOT = Path(__file__).resolve().parents[2]


def _dated_line(note_id: str, content: str, text: str) -> bool:
    return (
        re.search(rf"^- \[{re.escape(note_id)}\] \(\d{{4}}-\d{{2}}-\d{{2}}\) {re.escape(content)}$", text, re.MULTILINE)
        is not None
    )


@pytest.fixture
def migrated(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    return db_pg.get_engine()


def _columns(engine, table: str) -> dict[str, dict]:
    return {c["name"]: c for c in sa.inspect(engine).get_columns(table)}


def test_the_migration_adds_the_four_columns(migrated):
    sessions = _columns(migrated, "chat_sessions")
    revisions = _columns(migrated, "memory_item_revisions")

    assert sessions["memory_off"]["nullable"] is True
    assert "false" in str(sessions["memory_off"]["default"]).lower()
    for name in ("origin", "reason"):
        assert revisions[name]["nullable"] is True
    assert _columns(migrated, "memory_items")["replaces_item_id"]["nullable"] is True


def test_memory_off_round_trips_on_postgres_and_defaults_to_false(migrated):
    from app.chat.types import Surface
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    repo = ChatSessionPgRepository(migrated)
    plain = repo.create_session(user_email="a@example.com", surface=Surface.WEB)
    quiet = repo.create_session(user_email="a@example.com", surface=Surface.WEB, memory_off=True)

    assert repo.get_session(plain.id).memory_off is False
    assert repo.get_session(quiet.id).memory_off is True


def _grant_chat(user_id: str) -> None:
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP) or user_groups_repo().create(
        SYSTEM_EVERYONE_GROUP, is_system=True
    )
    everyone_gid = everyone["id"]
    user_group_members_repo().add_member(user_id, everyone_gid, source="system_seed")
    resource_grants_repo().create(everyone_gid, "chat", "chat", assigned_by="test")


def _notes_members(session) -> dict[str, bytes]:
    from app.chat.session_memory import session_memory_members

    return session_memory_members(session, None)


@pytest.fixture
def memory_world(migrated, monkeypatch, tmp_path):
    from types import SimpleNamespace

    import app.api.kai as kai_mod
    import app.chat.user_memory as um
    from app.auth.jwt import create_access_token
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo, users_repo

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    monkeypatch.setattr(um, "chat_user_memory_available", lambda: True)
    monkeypatch.setattr(kai_mod, "_chat_user_memory_available", lambda: True)

    users_repo().create(id="u1", email="analyst@example.com", name="Analyst")
    _grant_chat("u1")
    owner = users_repo().get_by_email("analyst@example.com")
    seeded = agents_repo().get_or_create_default("u1")
    agents_repo().update(seeded["id"], memory_write_mode="propose")
    um.set_personal_mode("u1", "propose")
    agent = agents_repo().get_by_id(seeded["id"])

    def conversation(**kw):
        return chat_session_repo().create_session(
            user_email="analyst@example.com", surface=Surface.WEB, agent_id=agent["id"], **kw
        )

    def bearer(session):
        token = create_access_token(
            user_id="u1",
            email="analyst@example.com",
            extra_claims={"scope": "mcp-oauth", "chat_session_id": session.id},
        )
        return f"Bearer {token}"

    return SimpleNamespace(kai=kai_mod, um=um, owner=owner, agent=agent, conversation=conversation, bearer=bearer)


def test_propose_approve_replace_and_the_next_conversations_workspace(memory_world):
    from src.repositories import memory_notes_repo
    from tests._notebook import note, reader_of

    kai_mod, um, agent = memory_world.kai, memory_world.um, memory_world.agent
    conversation, bearer = memory_world.conversation, memory_world.bearer

    first = conversation()
    proposed = um.remember_from_chat(bearer(first), content="Report volumes in hectolitres.")
    assert proposed["ok"] is True and proposed["status"] == "pending"

    members = _notes_members(conversation())
    assert b"hectolitres" not in members[".claude/rules/agnes_memory.md"], "a pending note is not loaded"

    wait_until(lambda: datetime.now(UTC) > first.started_at, timeout=1)
    memory_notes_repo().approve(proposed["id"], reader=reader_of(agent))
    assert b"hectolitres" not in _notes_members(first)[".claude/rules/agnes_memory.md"], (
        "a note activated after the conversation started is not loaded into it"
    )
    members = _notes_members(conversation())
    assert _dated_line(
        proposed["id"], "Report volumes in hectolitres.", members[".claude/rules/agnes_memory.md"].decode()
    )

    second = conversation()
    replacing = um.remember_from_chat(
        bearer(second),
        content="Report volumes in litres.",
        origin="observed",
        reason="asked for litres three times",
        replaces=proposed["id"],
    )
    assert replacing["ok"] is True and replacing["replaces"] == proposed["id"]
    row = note(agent, replacing["id"])
    assert (row["origin"], row["reason"], row["replaces_id"]) == (
        "observed",
        "asked for litres three times",
        proposed["id"],
    )

    from app.api.agents_admin import _serialize_memory

    serialized = _serialize_memory(note(agent, replacing["id"]), set())
    assert (serialized["origin"], serialized["reason"], serialized["replaces_id"]) == (
        "observed",
        "asked for litres three times",
        proposed["id"],
    )

    memory_notes_repo().approve(replacing["id"], reader=reader_of(agent))
    text = _notes_members(conversation())[".claude/rules/agnes_memory.md"].decode()
    assert _dated_line(replacing["id"], "Report volumes in litres.", text) and "hectolitres" not in text

    quiet = conversation(memory_off=True)
    assert um.remember_from_chat(bearer(quiet), content="x") == {"ok": False, "code": "memory_off_for_session"}
    assert ".claude/rules/agnes_memory.md" not in _notes_members(quiet)

    from app.chat.session_memory import personal_notes_agent

    assert personal_notes_agent(second, memory_world.owner)["id"] == agent["id"]


def test_the_first_memory_delivery_after_the_switch_posts_one_inbox_notice(memory_world, migrated):
    from src.repositories import agents_repo

    agent_id = memory_world.agent["id"]
    with migrated.begin() as conn:
        conn.execute(
            sa.text("UPDATE agents SET memory_write_mode = 'auto', memory_auto_notice_at = now() WHERE id = :id"),
            {"id": agent_id},
        )
    memory_world.um.set_personal_mode("u1", "auto")

    def notices() -> list[tuple[str, str]]:
        with migrated.connect() as conn:
            return [
                (r.user_id, r.url)
                for r in conn.execute(
                    sa.text("SELECT user_id, url FROM notifications WHERE event_key = :key"),
                    {"key": f"memory_auto_default:{agent_id}"},
                )
            ]

    _notes_members(memory_world.conversation())
    assert notices() == [("u1", "/settings/memory")]
    assert agents_repo().get_by_id(agent_id)["memory_auto_notice_at"] is None

    _notes_members(memory_world.conversation())
    assert len(notices()) == 1


def test_an_auto_mode_replacement_retires_the_replaced_note(memory_world):
    from app.chat.user_memory import set_personal_mode
    from src.repositories import agents_repo
    from tests._notebook import add_note, note

    kai_mod, um = memory_world.kai, memory_world.um
    agents_repo().update(memory_world.agent["id"], memory_write_mode="auto")
    set_personal_mode("u1", "auto")
    agent = agents_repo().get_or_create_default("u1")

    add_note(agent, "old1", "Report volumes in hectolitres.", status="active")

    result = um.remember_from_chat(
        memory_world.bearer(memory_world.conversation()), content="Report volumes in litres.", replaces="old1"
    )

    assert result["ok"] is True and result["status"] == "active"
    assert result["message"].startswith("Saved.")
    assert note(agent, "old1")["status"] == "archived"
    text = _notes_members(memory_world.conversation())[".claude/rules/agnes_memory.md"].decode()
    assert _dated_line(result["id"], "Report volumes in litres.", text) and "hectolitres" not in text


def _agent_and_note(note_id: str = "old1"):
    from src.repositories import agents_repo, users_repo
    from tests._notebook import add_note

    users_repo().create(id="u9", email="nine@example.com", name="Nine")
    agent = agents_repo().get_or_create_default("u9")
    add_note(agent, note_id, "Report volumes in hectolitres.", status="active")
    return agent


def _replacement(agent, status: str):
    from tests._notebook import add_note

    add_note(agent, "new1", "Report volumes in litres.", status=status, replaces_id="old1")


def _repo(agent):
    from src.repositories import memory_notes_repo
    from tests._notebook import reader_of

    repo, reader = memory_notes_repo(), reader_of(agent)
    return repo, reader, (lambda note_id: repo.get(note_id, reader=reader))


def test_an_active_note_created_with_a_replacement_retires_it_in_one_write(migrated):
    agent = _agent_and_note()
    _replacement(agent, "active")
    repo, reader, get = _repo(agent)

    assert get("old1")["status"] == "archived"
    assert get("new1")["status"] == "active"
    assert [row["id"] for row in repo.list_active(reader=reader)] == ["new1"]


def test_a_pending_note_with_a_replacement_retires_nothing(migrated):
    agent = _agent_and_note()
    _replacement(agent, "pending")
    assert _repo(agent)[2]("old1")["status"] == "active"


def test_reverting_an_approved_replacement_restores_the_replaced_note(migrated):
    agent = _agent_and_note()
    _replacement(agent, "pending")
    repo, reader, get = _repo(agent)
    repo.approve("new1", reader=reader)
    assert get("old1")["status"] == "archived"

    repo.revert("new1", reader=reader)

    assert get("new1")["status"] == "pending" and get("new1")["activated_at"] is None
    assert get("old1")["status"] == "active" and get("old1")["archived_at"] is None
    assert [row["id"] for row in repo.list_active(reader=reader)] == ["old1"]


def test_reverting_after_the_replaced_note_was_deleted_restores_nothing(migrated):
    agent = _agent_and_note()
    _replacement(agent, "pending")
    repo, reader, get = _repo(agent)
    repo.approve("new1", reader=reader)
    repo.erase("old1", reader=reader)

    repo.revert("new1", reader=reader)

    assert get("new1")["status"] == "pending"
    assert get("old1") is None


def test_revert_does_not_bring_back_a_note_the_owner_archived_before_the_approval(migrated):
    agent = _agent_and_note()
    _replacement(agent, "pending")
    repo, reader, get = _repo(agent)
    repo.archive("old1", reader=reader)
    repo.approve("new1", reader=reader)

    repo.revert("new1", reader=reader)

    assert get("new1")["status"] == "pending"
    assert get("old1")["status"] == "archived"
    assert repo.list_active(reader=reader) == []


def test_reverting_a_note_created_active_with_a_replacement_restores_the_replaced_note(migrated):
    agent = _agent_and_note()
    _replacement(agent, "active")
    repo, reader, get = _repo(agent)

    repo.revert("new1", reader=reader)

    assert get("new1")["status"] == "pending"
    assert get("old1")["status"] == "active"


def test_undoing_an_auto_saved_replacement_removes_it_and_restores_the_replaced_note(migrated):
    agent = _agent_and_note()
    _replacement(agent, "active")
    repo, reader, get = _repo(agent)
    assert get("old1")["status"] == "archived"

    assert repo.undo("new1", reader=reader) is True
    assert repo.undo("new1", reader=reader) is False

    assert get("new1")["status"] == "archived"
    assert get("old1")["status"] == "active" and get("old1")["archived_at"] is None
    assert [row["id"] for row in repo.list_active(reader=reader)] == ["old1"]


def test_restoring_a_note_a_later_note_replaced_is_refused_over_the_api(seeded_app_both):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("PG side only")
    from src.repositories import agents_repo, memory_notes_repo
    from tests._notebook import add_note, reader_of

    agent = agents_repo().get_or_create_default("analyst1")
    repo, reader = memory_notes_repo(), reader_of(agent)
    for note_id, replaces in (("a", None), ("b", "a"), ("c", "b")):
        add_note(agent, note_id, f"note {note_id}", status="active", replaces_id=replaces)

    r = seeded_app_both["client"].patch(
        f"/api/v1/agents/{agent['id']}/memories/a",
        json={"action": "restore"},
        headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
    )

    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "memory_superseded"
    assert repo.get("a", reader=reader)["status"] == "archived"
    assert [row["id"] for row in repo.list_active(reader=reader)] == ["c"]


def test_a_callers_note_reaches_only_that_callers_runs(memory_world):
    from app.chat.agent_profile import active_memories_for_readers
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import agents_repo, memory_notes_repo, users_repo
    from tests._notebook import add_note

    users_repo().create(id="u2", email="colleague@example.com", name="Colleague")
    agents_repo().create(id="named", owner_user_id="u1", name="Helper", slug="helper")
    named = agents_repo().get_by_id("named")
    add_note(named, "n-shared", "Use EUR.", status="active", shared=True)
    add_note(named, "n-caller", "Call me Bo.", status="active", written_by="u2")
    add_note(named, "n-owner", "I review on Fridays.", status="active", written_by="u1")

    def ids(readers):
        return {row["id"] for row in active_memories_for_readers(named, readers)}

    assert ids(["u2"]) == {"n-shared", "n-caller"}
    assert ids(["u1"]) == {"n-shared", "n-owner"}
    assert ids(["u1", "u2"]) == {"n-shared"}
    assert {row["id"] for row in active_memories_for_readers(named, ["u2"], shared_only=True)} == {"n-shared"}
    owner_view = {row["id"] for row in memory_notes_repo().list(reader=MemoryReader.notebook_of_agent("named"))}
    assert owner_view == {"n-shared", "n-caller", "n-owner"}
