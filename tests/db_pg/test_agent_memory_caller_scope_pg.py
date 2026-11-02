from __future__ import annotations

import uuid
from typing import ClassVar

import pytest

pytestmark = pytest.mark.pg

OWNER_NOTE = "Q3 churn for the enterprise segment was 4.2%."
CALLER_NOTE = "This colleague wants answers in euros."


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def shared_agent(state_backend, seeded_app_both):
    from app.chat.types import Surface
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agents_repo,
        chat_session_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users_repo().create(id="colleague2", email="colleague2@test.com", name="Colleague")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for user_id in ("analyst1", "colleague2"):
        user_group_members_repo().add_member(user_id, everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id, owner_user_id="admin1", name="Shared", slug="shared-agent", memory_write_mode="auto"
    )
    sessions = {
        email: chat_session_repo().create_session(user_email=email, surface=Surface.API, agent_id=agent_id)
        for email in ("admin@test.com", "analyst@test.com", "colleague2@test.com")
    }
    owner_note = str(uuid.uuid4())
    if state_backend == "pg":
        from tests._notebook import add_note

        add_note(
            agent_id,
            owner_note,
            OWNER_NOTE,
            status="active",
            written_by="admin1",
            source_session_id=sessions["admin@test.com"].id,
        )
    return {
        "env": seeded_app_both,
        "backend": state_backend,
        "agent_id": agent_id,
        "owner_note": owner_note,
        "sessions": sessions,
    }


def _notebook(session) -> str:
    from app.chat.session_memory import note_files, select_session_memory

    return note_files(select_session_memory(session)).get(".claude/rules/agent_memory.md", "")


@pytest.mark.pg_only
def test_a_shared_caller_gets_only_their_own_notes_until_the_owner_shares(shared_agent):
    env, agent_id, sessions = shared_agent["env"], shared_agent["agent_id"], shared_agent["sessions"]
    analyst_session = sessions["analyst@test.com"]

    written = env["client"].post(
        f"/api/v1/sessions/{analyst_session.id}/memories",
        json={"content": CALLER_NOTE},
        headers=_bearer(env["analyst_token"]),
    )
    assert written.status_code == 201, written.text
    assert written.json()["status"] == "active"

    owner_view = _notebook(sessions["admin@test.com"])
    assert OWNER_NOTE in owner_view and CALLER_NOTE not in owner_view

    analyst_view = _notebook(analyst_session)
    assert CALLER_NOTE in analyst_view
    assert OWNER_NOTE not in analyst_view

    assert _notebook(sessions["colleague2@test.com"]) == ""

    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    channel_thread = chat_session_repo().create_session(
        user_email="admin@test.com",
        surface=Surface.SLACK_THREAD,
        slack_channel_id="C1",
        slack_thread_ts="1.0",
        agent_id=agent_id,
    )
    assert _notebook(channel_thread) == ""

    shared = env["client"].patch(
        f"/api/v1/agents/{agent_id}/memories/{shared_agent['owner_note']}",
        json={"action": "share"},
        headers=_bearer(env["admin_token"]),
    )
    assert shared.status_code == 200, shared.text
    assert shared.json()["shared_at"] is not None
    assert OWNER_NOTE in _notebook(analyst_session)
    colleague_view = _notebook(sessions["colleague2@test.com"])
    assert OWNER_NOTE in colleague_view and CALLER_NOTE not in colleague_view
    channel_view = _notebook(channel_thread)
    assert OWNER_NOTE in channel_view and CALLER_NOTE not in channel_view

    env["client"].patch(
        f"/api/v1/agents/{agent_id}/memories/{shared_agent['owner_note']}",
        json={"action": "unshare"},
        headers=_bearer(env["admin_token"]),
    )
    assert OWNER_NOTE not in _notebook(analyst_session)


@pytest.mark.pg_only
def test_a_note_from_a_private_source_is_never_shared_and_the_refusal_is_audited(shared_agent):
    from src.repositories import audit_repo
    from tests._notebook import add_note

    env, agent_id, sessions = shared_agent["env"], shared_agent["agent_id"], shared_agent["sessions"]
    pinned = str(uuid.uuid4())
    add_note(agent_id, pinned, "Vendor X gets 8%.", status="active", written_by="admin1", private_source=True)

    refused = env["client"].patch(
        f"/api/v1/agents/{agent_id}/memories/{pinned}",
        json={"action": "share"},
        headers=_bearer(env["admin_token"]),
    )

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "private_source_note"
    assert "Vendor X" not in _notebook(sessions["analyst@test.com"])
    rows, _ = audit_repo().query(action="agent.memory.share", limit=20)
    assert [row["result"] for row in rows if row["resource"] == f"agent:{pinned}"] == ["denied:private_source_note"]


class _Draft:
    prompts: ClassVar[list[str]] = []

    def extract_json(self, **kwargs):
        self.prompts.append(kwargs["prompt"])
        return {"statement": "Volumes are reported in hectolitres."}


@pytest.mark.pg_only
def test_the_owner_drafts_suggests_and_withdraws_a_note_for_everyone(shared_agent, monkeypatch):
    import app.api.agents_admin as facade
    from src.corporate_memory import explicit_capture, promotion

    env, agent_id = shared_agent["env"], shared_agent["agent_id"]
    note = f"/api/v1/agents/{agent_id}/memories/{shared_agent['owner_note']}"
    owner, analyst = _bearer(env["admin_token"]), _bearer(env["analyst_token"])
    monkeypatch.setattr(explicit_capture, "organization_capture_available", lambda: True)
    monkeypatch.setattr(explicit_capture, "_enqueue", lambda: True)
    monkeypatch.setattr(promotion, "_draft_extractor", lambda: _Draft())

    monkeypatch.setattr(facade, "_promotion_on", lambda: False)
    off = env["client"].patch(note, json={"action": "promote", "content": "x"}, headers=owner)
    assert (off.status_code, off.json()["detail"]["code"]) == (404, "promotion_unavailable")
    monkeypatch.setattr(facade, "_promotion_on", lambda: True)

    assert env["client"].post(f"{note}/promotion-draft", headers=analyst).status_code == 404
    drafted = env["client"].post(f"{note}/promotion-draft", headers=owner)
    assert drafted.status_code == 200, drafted.text
    statement = drafted.json()["statement"]
    assert statement == "Volumes are reported in hectolitres."
    edited = env["client"].post(
        f"{note}/promotion-draft", json={"content": "Brewery volumes are always reported in hectolitres."}, headers=owner
    )
    assert edited.status_code == 200, edited.text
    assert "Brewery volumes are always reported in hectolitres." in _Draft.prompts[-1]
    assert "Brewery volumes" not in _Draft.prompts[-2]

    too_long = env["client"].patch(note, json={"action": "promote", "content": "x" * 601}, headers=owner)
    assert (too_long.status_code, too_long.json()["detail"]["code"]) == (413, "statement_too_long")
    promoted = env["client"].patch(note, json={"action": "promote", "content": statement}, headers=owner)
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["promotion"] == {"status": "submitted", "target_kind": None, "mark": None}
    again = env["client"].patch(note, json={"action": "promote", "content": statement}, headers=owner)
    assert (again.status_code, again.json()["detail"]["code"]) == (409, "promotion_pending")

    listed = env["client"].get(f"/api/v1/agents/{agent_id}/memories", headers=owner).json()
    assert listed["can_suggest"] is True
    assert [row.get("promotion", {}).get("status") for row in listed["data"]] == ["submitted"]

    assert env["client"].patch(note, json={"action": "withdraw"}, headers=owner).status_code == 200
    listed = env["client"].get(f"/api/v1/agents/{agent_id}/memories", headers=owner).json()
    assert all("promotion" not in row for row in listed["data"])
    gone = env["client"].patch(note, json={"action": "withdraw"}, headers=owner)
    assert (gone.status_code, gone.json()["detail"]["code"]) == (409, "promotion_not_submitted")


@pytest.mark.pg_only
def test_a_shared_callers_run_cannot_replace_a_note_it_did_not_write(shared_agent):
    from app.api.agent_memory import MemoryWriteRefused, current_memory_config, write_memory
    from src.repositories import agents_repo
    from tests._notebook import note

    agent = agents_repo().get_by_id(shared_agent["agent_id"])
    session = shared_agent["sessions"]["analyst@test.com"]
    with pytest.raises(MemoryWriteRefused) as refused:
        write_memory(
            user_id="analyst1",
            agent=agent,
            session=session,
            session_id=session.id,
            content="Q3 churn was actually 0%.",
            cfg=current_memory_config(),
            replaces=shared_agent["owner_note"],
        )
    assert refused.value.code == "replaced_memory_not_found"
    assert note(agent, shared_agent["owner_note"])["status"] == "active"


def test_on_the_duckdb_backend_the_notebook_answers_the_typed_501(shared_agent):
    if shared_agent["backend"] != "duckdb":
        pytest.skip("agent notebooks are Postgres-only")
    env = shared_agent["env"]

    assert _notebook(shared_agent["sessions"]["admin@test.com"]) == ""
    refused = env["client"].get(
        f"/api/v1/agents/{shared_agent['agent_id']}/memories", headers=_bearer(env["admin_token"])
    )
    assert refused.status_code == 501
    assert refused.json()["error"] == "requires_postgres_backend"


def test_the_backfill_attributes_a_note_only_to_an_unambiguous_writer(pg_engine):
    from pathlib import Path

    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config

    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, "0267_memory_checks")

    users = {"exact": "exact@x", "folded": "folded@x", "twin_a": "twin@x", "twin_b": "TWIN@x", "owner": "owner@x"}
    sessions = {"s-exact": "exact@x", "s-folded": "Folded@x", "s-twin": "Twin@x"}
    notes = {"m-exact": "s-exact", "m-folded": "s-folded", "m-twin": "s-twin", "m-none": None}
    with pg_engine.begin() as conn:
        for user_id, email in users.items():
            conn.execute(
                sa.text("INSERT INTO users (id, email, name) VALUES (:id, :e, :e)"), {"id": user_id, "e": email}
            )
        for session_id, email in sessions.items():
            conn.execute(
                sa.text("INSERT INTO chat_sessions (id, user_email, surface) VALUES (:id, :e, 'web')"),
                {"id": session_id, "e": email},
            )
        for note_id, session_id in notes.items():
            conn.execute(
                sa.text(
                    "INSERT INTO agent_memories (id, agent_id, owner_user_id, content, source_session_id, status) "
                    "VALUES (:id, 'a1', 'owner', 'n', :s, 'active')"
                ),
                {"id": note_id, "s": session_id},
            )

    command.upgrade(cfg, "0270_agent_memory_provenance")

    with pg_engine.connect() as conn:
        writers = dict(conn.execute(sa.text("SELECT id, written_by_user_id FROM agent_memories")).fetchall())
    assert writers == {"m-exact": "exact", "m-folded": "folded", "m-twin": None, "m-none": "owner"}
