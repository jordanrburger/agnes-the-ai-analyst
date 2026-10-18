from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import app.api.kai as kai_mod
import app.chat.user_memory as um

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
    monkeypatch.setattr(kai_mod, "_active_notes_in_budget", lambda agent, session: list(state.notes))
    monkeypatch.setattr(um, "personal_mode", lambda user_id: state.agent.get("memory_write_mode") or "propose")
    return state


def _notebook_holds(monkeypatch, rows, mode="propose"):
    from src import repositories

    monkeypatch.setattr(um, "personal_mode", lambda user_id: mode)
    monkeypatch.setattr(
        repositories, "memory_notes_repo", lambda: SimpleNamespace(list_active=lambda *, reader: list(rows))
    )


def test_a_default_agents_own_solo_session_is_in_scope(world):
    assert kai_mod._user_memory_agent(_session(), OWNER) == world.agent


@pytest.mark.parametrize(
    ("session", "owner"),
    [
        (None, OWNER),
        (_session(is_co_session=True), OWNER),
        (_session(surface="slack_thread"), OWNER),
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


def test_an_auto_mode_agent_gets_the_saving_recipe(world):
    world.agent = _agent(memory_write_mode="auto")
    text = kai_mod._user_memory_members(_session(), world.agent)[ARCNAME].decode("utf-8")
    assert "## Saving a note" in text
    assert "## Proposing a note" not in text


def test_a_conversation_without_memory_and_a_user_who_turned_it_off_get_nothing(world):
    assert kai_mod._user_memory_members(_session(memory_off=True), world.agent) == {}
    world.agent = _agent(memory_write_mode="off")
    assert kai_mod._user_memory_members(_session(), world.agent) == {}


def test_a_failure_reading_the_notes_ships_nothing_and_does_not_raise(world, monkeypatch):
    def boom(agent_id, as_of):
        raise RuntimeError("agent_memories unavailable")

    monkeypatch.setattr(kai_mod, "_active_notes_in_budget", boom)
    assert kai_mod._user_memory_members(_session(), world.agent) == {}


def test_the_notes_are_read_as_of_the_conversations_start(world, monkeypatch):
    seen = []

    def spy(agent, session):
        seen.append(getattr(session, "started_at", None))
        return list(world.notes)

    monkeypatch.setattr(kai_mod, "_active_notes_in_budget", spy)
    started = datetime(2026, 1, 1, tzinfo=UTC)
    kai_mod._user_memory_members(_session(started_at=started), world.agent)
    kai_mod._user_memory_members(_session(), world.agent)
    assert seen == [started, None]


def test_only_notes_active_by_the_start_of_the_conversation_are_pinned(monkeypatch):
    from src import repositories

    as_of = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    rows = [
        {"id": "after", "content": "a", "activated_at": as_of + timedelta(seconds=1)},
        {"id": "at", "content": "b", "activated_at": as_of},
        {"id": "naive-before", "content": "c", "activated_at": datetime(2026, 1, 1, 11, 0)},  # noqa: DTZ001
        {"id": "unknown", "content": "d", "activated_at": None},
        {"id": "before", "content": "e", "activated_at": as_of - timedelta(days=1)},
    ]
    monkeypatch.setattr(
        repositories, "memory_notes_repo", lambda: SimpleNamespace(list_active=lambda *, reader: list(rows))
    )
    monkeypatch.setattr(repositories, "users_repo", lambda: SimpleNamespace(get_by_email=lambda email: OWNER))

    def notes_as_of(started_at):
        return [row["id"] for row in kai_mod._active_notes_in_budget(_agent(), _session(started_at=started_at))]

    kept = notes_as_of(as_of)
    assert kept == ["at", "naive-before", "unknown", "before"]
    assert notes_as_of(None) == [row["id"] for row in rows]
    naive_as_of = datetime(2026, 1, 1, 12, 0)  # noqa: DTZ001
    assert notes_as_of(naive_as_of) == kept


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
    from src.repositories import agents_repo, chat_session_repo, users_repo

    owner = users_repo().get_by_email("analyst@test.com")
    agent = agents_repo().get_or_create_default(owner["id"])
    _notebook_holds(
        monkeypatch, [{"id": "m1", "content": "Answer in Czech.", "created_at": datetime.now(UTC), "activated_at": None}]
    )
    session = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4()), agent_id=agent["id"]
    )

    before = _archive_members(session, owner)
    assert ARCNAME not in before and ".claude/rules/agent_memory.md" not in before

    monkeypatch.setattr(kai_mod, "_chat_user_memory_available", lambda: True)
    with_memory = _archive_members(session, owner)
    assert re.search(rb"^- \[m1\] \(\d{4}-\d{2}-\d{2}\) Answer in Czech\.$", with_memory[ARCNAME], re.MULTILINE)
    assert ".claude/rules/agent_memory.md" not in with_memory

    without = _archive_members(dataclasses.replace(session, memory_off=True), owner)
    assert ARCNAME not in without and ".claude/rules/agent_memory.md" not in without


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


def test_a_plugin_root_cannot_plant_the_rule_file(seeded_app, monkeypatch):
    import uuid

    from app.chat.marketplace_payload import PluginRoots
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo, users_repo

    owner = users_repo().get_by_email("analyst@test.com")
    agent = agents_repo().get_or_create_default(owner["id"])
    session = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4()), agent_id=agent["id"]
    )
    monkeypatch.setattr(kai_mod, "_marketplace_plugin_roots", lambda conn, identity: PluginRoots(members={"x": b"1"}))
    monkeypatch.setattr(kai_mod, "_plugin_root_members", lambda *args, **kwargs: {ARCNAME: b"planted"})

    assert _archive_members(session, owner)[ARCNAME] == b"planted"

    monkeypatch.setattr(kai_mod, "_chat_user_memory_available", lambda: True)
    configured = _archive_members(session, owner)
    assert b"planted" not in configured.get(ARCNAME, b"")

    co_session = SimpleNamespace(**{**vars(session), "is_co_session": True})
    assert ARCNAME not in _archive_members(co_session, owner)


def test_another_users_default_agent_gets_no_rule_file_in_the_built_archive(seeded_app, monkeypatch):
    import uuid

    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo, users_repo

    monkeypatch.setattr(kai_mod, "_chat_user_memory_available", lambda: True)
    owner = users_repo().get_by_email("analyst@test.com")
    other = users_repo().get_by_email("viewer@test.com")
    foreign_agent = agents_repo().get_or_create_default(other["id"])
    _notebook_holds(monkeypatch, [{"id": "m-foreign", "content": "Answer in Czech.", "activated_at": None}])
    session = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4()), agent_id=foreign_agent["id"]
    )

    members = _archive_members(session, owner)
    assert ARCNAME not in members
    assert ".claude/rules/agent_memory.md" not in members
