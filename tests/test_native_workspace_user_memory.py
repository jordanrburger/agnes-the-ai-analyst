from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import app.chat.session_context as context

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
    import app.chat.user_memory as user_memory

    state = SimpleNamespace(
        available=True,
        mode="propose",
        agent=_agent(),
        notes=[{"id": "m2", "content": "Answer in Czech."}, {"id": "m1", "content": "Report volumes in hectolitres."}],
    )
    monkeypatch.setattr(user_memory, "personal_mode", lambda user_id: state.mode)
    monkeypatch.setattr(context, "_chat_user_memory_available", lambda: state.available)
    monkeypatch.setattr(context, "_agent_row", lambda agent_id: state.agent if agent_id == "a1" else None)
    monkeypatch.setattr(context, "_active_notes_in_budget", lambda agent, session: list(state.notes))
    return state


def test_a_default_agents_own_solo_session_is_in_scope(world):
    assert context._user_memory_agent(_session(), OWNER) == world.agent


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
    assert context._user_memory_agent(session, owner) is None


@pytest.mark.parametrize("change", [{"is_default": False}, {"deleted_at": "2026-01-01"}])
def test_a_configured_or_deleted_agent_is_out_of_scope(world, change):
    world.agent = _agent(**change)
    assert context._user_memory_agent(_session(), OWNER) is None


def test_unavailable_means_out_of_scope(world):
    world.available = False
    assert context._user_memory_agent(_session(), OWNER) is None


def test_the_rule_file_carries_the_notes_and_the_recipe(world):
    members = context._user_memory_members(_session(), world.agent)
    text = members[ARCNAME].decode("utf-8")
    assert "- [m2] Answer in Czech.\n- [m1] Report volumes in hectolitres." in text
    assert "## Proposing a note" in text


def test_an_auto_mode_agent_gets_the_saving_recipe(world):
    world.mode = "auto"
    text = context._user_memory_members(_session(), world.agent)[ARCNAME].decode("utf-8")
    assert "## Saving a note" in text
    assert "## Proposing a note" not in text


def test_a_conversation_without_memory_and_a_user_who_turned_it_off_get_nothing(world):
    assert context._user_memory_members(_session(memory_off=True), world.agent) == {}
    world.mode = "off"
    assert context._user_memory_members(_session(), world.agent) == {}


def test_a_failure_reading_the_notes_ships_nothing_and_does_not_raise(world, monkeypatch):
    def boom(agent_id, as_of):
        raise RuntimeError("agent_memories unavailable")

    monkeypatch.setattr(context, "_active_notes_in_budget", boom)
    assert context._user_memory_members(_session(), world.agent) == {}


def test_the_notes_are_read_as_of_the_conversations_start(world, monkeypatch):
    seen = []

    def spy(agent, session):
        seen.append(getattr(session, "started_at", None))
        return list(world.notes)

    monkeypatch.setattr(context, "_active_notes_in_budget", spy)
    started = datetime(2026, 1, 1, tzinfo=UTC)
    context._user_memory_members(_session(started_at=started), world.agent)
    context._user_memory_members(_session(), world.agent)
    assert seen == [started, None]


def test_only_notes_active_by_the_start_of_the_conversation_are_pinned(monkeypatch):
    from src import repositories
    from src.sharepoint_access import manifest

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
    monkeypatch.setattr(manifest, "readable_agent_memories", lambda scopes, memories: list(memories))
    monkeypatch.setattr(repositories, "users_repo", lambda: SimpleNamespace(get_by_email=lambda email: OWNER))

    def notes_as_of(started_at):
        return [row["id"] for row in context._active_notes_in_budget(_agent(), _session(started_at=started_at))]

    kept = notes_as_of(as_of)
    assert kept == ["at", "naive-before", "unknown", "before"]
    assert notes_as_of(None) == [row["id"] for row in rows]
    naive_as_of = datetime(2026, 1, 1, 12, 0)  # noqa: DTZ001
    assert notes_as_of(naive_as_of) == kept


def test_two_builds_are_byte_identical(world):
    assert context._user_memory_members(_session(), world.agent) == context._user_memory_members(
        _session(), world.agent
    )
