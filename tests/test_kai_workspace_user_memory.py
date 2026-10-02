"""User memory in the engine archive: whose notebook, when, and never as a failure."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import app.api.kai as kai_mod

ARCNAME = ".claude/rules/agnes_memory.md"
OWNER = {"id": "u1", "email": "analyst@example.com"}


def _session(**kw):
    base = {
        "id": "s1",
        "user_email": "analyst@example.com",
        "is_co_session": False,
        "agent_id": "a1",
        "memory_off": False,
        "profile": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _agent(**kw):
    base = {"id": "a1", "owner_user_id": "u1", "is_default": True, "deleted_at": None, "memory_write_mode": "propose"}
    base.update(kw)
    return base


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(
        available=True,
        agent=_agent(),
        notes=[{"id": "m2", "content": "Answer in Czech."}, {"id": "m1", "content": "Report volumes in hectolitres."}],
    )
    monkeypatch.setattr(kai_mod, "_chat_user_memory_available", lambda: state.available)
    monkeypatch.setattr(kai_mod, "_agent_row", lambda agent_id: state.agent if agent_id == "a1" else None)
    monkeypatch.setattr(kai_mod, "_active_notes_in_budget", lambda agent_id: list(state.notes))
    return state


def test_a_default_agents_own_solo_session_is_in_scope(world):
    assert kai_mod._user_memory_agent(_session(), OWNER) == world.agent


@pytest.mark.parametrize(
    ("session", "owner"),
    [
        (None, OWNER),
        (_session(is_co_session=True), OWNER),
        (_session(agent_id=None), OWNER),
        (_session(profile="agent-builder"), OWNER),
        (_session(agent_id="gone"), OWNER),
        (_session(), None),
        (_session(), {"id": "someone-else", "email": "x@example.com"}),
    ],
)
def test_anything_else_is_out_of_scope(world, session, owner):
    assert kai_mod._user_memory_agent(session, owner) is None


@pytest.mark.parametrize("change", [{"is_default": False}, {"deleted_at": "2026-01-01"}])
def test_a_configured_or_deleted_agent_is_out_of_scope(world, change):
    world.agent = _agent(**change)
    assert kai_mod._user_memory_agent(_session(), OWNER) is None


def test_unavailable_means_out_of_scope(world):
    world.available = False
    assert kai_mod._user_memory_agent(_session(), OWNER) is None


def test_the_rule_file_carries_the_notes_and_the_recipe(world):
    members = kai_mod._user_memory_members(_session(), world.agent)
    text = members[ARCNAME].decode("utf-8")
    assert "- [m2] Answer in Czech.\n- [m1] Report volumes in hectolitres." in text
    assert "## Proposing a note" in text


def test_a_conversation_without_memory_and_a_user_who_turned_it_off_get_nothing(world):
    assert kai_mod._user_memory_members(_session(memory_off=True), world.agent) == {}
    assert kai_mod._user_memory_members(_session(), _agent(memory_write_mode="off")) == {}


def test_a_failure_reading_the_notes_ships_nothing_and_does_not_raise(world, monkeypatch):
    def boom(agent_id):
        raise RuntimeError("agent_memories unavailable")

    monkeypatch.setattr(kai_mod, "_active_notes_in_budget", boom)
    assert kai_mod._user_memory_members(_session(), world.agent) == {}


def test_two_builds_are_byte_identical(world):
    assert kai_mod._user_memory_members(_session(), world.agent) == kai_mod._user_memory_members(
        _session(), world.agent
    )


def _archive_members(session, owner) -> dict[str, bytes]:
    import io
    import tarfile

    archive = kai_mod._build_workspace_archive(session, owner=owner)
    assert archive is not None
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}


def test_the_built_archive_swaps_the_inert_notebook_file_for_the_rule_file(seeded_app, monkeypatch):
    import dataclasses
    import uuid

    from app.chat.types import Surface
    from src.repositories import agent_memories_repo, agents_repo, chat_session_repo, users_repo

    owner = users_repo().get_by_email("analyst@test.com")
    agent = agents_repo().get_or_create_default(owner["id"])
    agent_memories_repo().create(
        id="m1",
        agent_id=agent["id"],
        owner_user_id=owner["id"],
        content="Answer in Czech.",
        source_session_id=None,
        status="active",
    )
    session = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4()), agent_id=agent["id"]
    )

    before = _archive_members(session, owner)
    assert ARCNAME not in before and ".claude/agent-memory.md" in before, "unavailable: exactly as today"

    monkeypatch.setattr(kai_mod, "_chat_user_memory_available", lambda: True)
    with_memory = _archive_members(session, owner)
    assert b"- [m1] Answer in Czech." in with_memory[ARCNAME]
    assert ".claude/agent-memory.md" not in with_memory

    without = _archive_members(dataclasses.replace(session, memory_off=True), owner)
    assert ARCNAME not in without and ".claude/agent-memory.md" not in without


def test_a_templates_own_rule_file_survives_only_while_the_feature_is_unavailable(seeded_app, monkeypatch, tmp_path):
    import dataclasses
    import shutil
    import uuid

    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo, users_repo

    template = tmp_path / "template"
    shutil.copytree(kai_mod._workspace_source()[0], template)
    (template / ".claude" / "rules").mkdir(parents=True, exist_ok=True)
    (template / ARCNAME).write_text("the template's own rule\n", encoding="utf-8")
    monkeypatch.setattr(kai_mod, "_workspace_source", lambda: (template, False))

    owner = users_repo().get_by_email("analyst@test.com")
    agent = agents_repo().get_or_create_default(owner["id"])
    session = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4()), agent_id=agent["id"]
    )

    assert _archive_members(session, owner)[ARCNAME] == b"the template's own rule\n"

    monkeypatch.setattr(kai_mod, "_chat_user_memory_available", lambda: True)
    configured = dataclasses.replace(session, is_co_session=True)
    assert ARCNAME not in _archive_members(configured, owner)
