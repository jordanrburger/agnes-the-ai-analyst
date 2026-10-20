from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import app.api.kai as kai_mod
import app.chat.session_memory as sm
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
        "surface": "web",
        "origin": None,
        "channel_thread_id": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _agent(**kw):
    base = {"id": "a1", "owner_user_id": "u1", "is_default": True, "deleted_at": None, "memory_write_mode": "propose"}
    base.update(kw)
    return base


@pytest.fixture
def world(monkeypatch):
    from app.chat import agent_profile

    state = SimpleNamespace(
        available=True,
        mode="propose",
        agent=_agent(),
        notes=[{"id": "m2", "content": "Answer in Czech."}, {"id": "m1", "content": "Report volumes in hectolitres."}],
    )
    monkeypatch.setattr(um, "chat_user_memory_available", lambda: state.available)
    monkeypatch.setattr(um, "personal_mode", lambda user_id: state.mode)
    monkeypatch.setattr(sm, "_agent_row", lambda agent_id: state.agent if agent_id == "a1" else None)
    monkeypatch.setattr(sm, "_personal_notes", lambda person_id, as_of: list(state.notes))
    monkeypatch.setattr(sm, "_organisation_ranked", lambda subject, as_of: [])
    monkeypatch.setattr(
        agent_profile, "memory_reader_ids", lambda session: [] if session.is_co_session else [OWNER["id"]]
    )
    monkeypatch.setattr(agent_profile, "active_memories_for_readers", lambda *a, **k: [])
    monkeypatch.setattr("app.services.memory_auto_default_notify.notify_memory_auto_default", lambda agent: None)
    return state


def _notebook_holds(monkeypatch, rows, mode="propose"):
    from src import repositories

    monkeypatch.setattr(um, "personal_mode", lambda user_id: mode)
    monkeypatch.setattr(
        repositories, "memory_notes_repo", lambda: SimpleNamespace(list_active=lambda *, reader: list(rows))
    )


def _personal_file(session, owner=OWNER) -> str | None:
    data = sm.session_memory_members(session, owner).get(ARCNAME)
    return None if data is None else data.decode("utf-8")


def test_a_default_agents_own_solo_session_is_in_scope(world):
    assert sm.personal_notes_agent(_session(), OWNER) == world.agent


def test_an_agent_the_person_owns_gets_their_notes_read_only(world):
    world.agent = _agent(is_default=False)
    text = _personal_file(_session())
    assert text is not None and "- [m2] Answer in Czech." in text
    assert "## Proposing a note" not in text and "## Saving a note" not in text


@pytest.mark.parametrize(
    ("session", "owner"),
    [
        (None, OWNER),
        (_session(is_co_session=True), OWNER),
        (_session(surface="slack_thread"), OWNER),
        (_session(agent_id=None), OWNER),
        (_session(profile="agent-builder"), OWNER),
        (_session(agent_id="gone"), OWNER),
        (_session(memory_off=True), OWNER),
        (_session(channel_thread_id="t1"), OWNER),
        (_session(origin="schedule"), OWNER),
        (_session(origin="shared"), OWNER),
        (_session(origin="foreign_driver"), OWNER),
        (_session(origin="slack_routed"), OWNER),
        (_session(origin="agent_pat"), OWNER),
        (_session(surface="api"), OWNER),
        (_session(), {"id": "someone-else", "email": "x@example.com"}),
    ],
)
def test_notes_reach_only_the_persons_private_conversations(world, session, owner):
    assert sm.personal_notes_agent(session, owner) is None
    if session is not None:
        assert ARCNAME not in sm.session_memory_members(session, owner)


def test_a_delegated_child_gets_notes_only_when_every_parent_is_private_to_the_person(world, monkeypatch):
    someone_elses = _agent(id="a9", owner_user_id="someone-else", is_default=False)
    parents = {"own": _session(id="own"), "shared-agent": _session(id="shared-agent", agent_id="a9")}
    monkeypatch.setattr(sm, "_agent_row", lambda agent_id: {"a1": world.agent, "a9": someone_elses}.get(agent_id))
    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: SimpleNamespace(get_session=parents.get))

    assert sm.personal_notes_agent(_session(delegated_from="own"), OWNER) == world.agent
    assert sm.personal_notes_agent(_session(delegated_from="shared-agent"), OWNER) is None
    assert sm.personal_notes_agent(_session(delegated_from="gone"), OWNER) is None


@pytest.mark.parametrize("origin", ["session", "user_pat", "slack_dm"])
def test_the_private_origins_receive_notes(world, origin):
    assert sm.personal_notes_agent(_session(origin=origin), OWNER) == world.agent


@pytest.mark.parametrize(
    "change",
    [{"deleted_at": "2026-01-01"}, {"owner_user_id": "someone-else"}, {"is_default": False, "owner_user_id": "x"}],
)
def test_a_deleted_agent_or_someone_elses_agent_never_gets_notes(world, change):
    world.agent = _agent(**change)
    assert sm.personal_notes_agent(_session(), OWNER) is None


def test_an_admin_viewing_as_the_person_never_reads_their_notes(world):
    from src.source_access.principal import with_read_actor

    viewed = with_read_actor(dict(OWNER), actor_user_id="admin-1", via="view_as_ticket")
    assert sm.personal_bundle(viewed, own=True) is None
    assert sm.searchable_notes(viewed, chat_session_id=None, own=True) == {}
    assert sm.searchable_notes(dict(OWNER), chat_session_id=None, own=False) == {}
    assert sm.searchable_notes(dict(OWNER), chat_session_id=None, own=True)


def test_unavailable_or_off_means_no_notes(world):
    world.available = False
    assert sm.personal_notes_agent(_session(), OWNER) is None
    world.available = True
    world.mode = "off"
    assert sm.personal_notes_agent(_session(), OWNER) is None


def test_a_zero_budget_ships_no_notes_file(world, monkeypatch):
    from src.corporate_memory.allocation import RulesBudget

    monkeypatch.setattr(sm, "_budget", lambda: RulesBudget.from_settings({"rules_budget_tokens": 0}))
    assert ARCNAME not in sm.session_memory_members(_session(), OWNER)


def test_the_rule_file_carries_the_notes_and_the_recipe(world):
    text = _personal_file(_session())
    assert "- [m2] Answer in Czech.\n- [m1] Report volumes in hectolitres." in text
    assert "## Proposing a note" in text


def test_an_auto_mode_person_gets_the_saving_recipe(world):
    world.mode = "auto"
    text = _personal_file(_session())
    assert "## Saving a note" in text
    assert "## Proposing a note" not in text


def test_a_failure_reading_the_notes_ships_nothing_and_does_not_raise(world, monkeypatch):
    def boom(person_id, as_of):
        raise RuntimeError("memory_notes unavailable")

    monkeypatch.setattr(sm, "_personal_notes", boom)
    assert _personal_file(_session()) is None


def test_the_notes_are_read_as_of_the_conversations_start(world, monkeypatch):
    seen = []

    def spy(person_id, as_of):
        seen.append(as_of)
        return list(world.notes)

    monkeypatch.setattr(sm, "_personal_notes", spy)
    started = datetime(2026, 1, 1, tzinfo=UTC)
    sm.session_memory_members(_session(started_at=started), OWNER)
    sm.session_memory_members(_session(), OWNER)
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

    def notes_as_of(started_at):
        return [row["id"] for row in sm._personal_notes("u1", started_at)]

    kept = notes_as_of(as_of)
    assert kept == ["at", "naive-before", "unknown", "before"]
    assert notes_as_of(None) == [row["id"] for row in rows]
    naive_as_of = datetime(2026, 1, 1, 12, 0)  # noqa: DTZ001
    assert notes_as_of(naive_as_of) == kept


def test_two_builds_are_byte_identical(world):
    assert sm.session_memory_members(_session(), OWNER) == sm.session_memory_members(_session(), OWNER)


def test_both_providers_ship_the_same_memory_files(world, monkeypatch, tmp_path):
    from app.chat import agent_profile, session_context

    world.agent = _agent(is_default=False)
    lesson = "Report every figure in EUR and name the source table. " * 8
    agent_notes = [{"id": "g1", "content": "Report in EUR.", "observed_at": "2026-10-01"}] + [
        {"id": f"g{i}", "content": lesson, "observed_at": "2026-09-01"} for i in range(2, 80)
    ]
    rule = "Prices exclude VAT unless the invoice says otherwise. " * 8
    items = [{"id": "i1", "revision": 1, "title": "VAT", "content": "Prices exclude VAT."}] + [
        {"id": f"i{i}", "revision": 1, "title": f"Rule {i}", "content": rule} for i in range(2, 80)
    ]
    monkeypatch.setattr(agent_profile, "active_memories_for_readers", lambda *a, **k: list(agent_notes))
    monkeypatch.setattr(sm, "_organisation_ranked", lambda subject, as_of: list(items))
    monkeypatch.setattr("app.chat.session_identity.content_principal", lambda session, owner: owner)
    monkeypatch.setattr("app.chat.memory_rules.render_check_session_rules", lambda session: None)
    monkeypatch.setattr("app.chat.memory_rules.decisions_payload", lambda *a: None)
    monkeypatch.setattr("app.chat.memory_rules.record_session_memory_delivery", lambda *a, **k: 0)
    monkeypatch.setattr("app.chat.memory_rules.record_session_decision_delivery", lambda *a, **k: 0)
    session = _session()

    engine = kai_mod._session_memory_members(session, None, OWNER)
    native = session_context._memory_rule_members(session, None, OWNER)
    monkeypatch.setattr("src.repositories.users_repo", lambda: SimpleNamespace(get_by_email=lambda email: dict(OWNER)))
    session_dir = tmp_path / "users" / "u1" / "sessions" / "s1"
    session_dir.mkdir(parents=True)
    assert sm.write_agent_notes(session, session_dir) > 0
    native[".claude/rules/agent_memory.md"] = (session_dir / ".claude/rules/agent_memory.md").read_bytes()

    assert engine == native
    assert set(engine) == {".claude/rules/km_approved.md", ARCNAME, ".claude/rules/agent_memory.md"}
    assert b"- [g1] (2026-10-01) Report in EUR." in engine[".claude/rules/agent_memory.md"]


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
        monkeypatch,
        [{"id": "m1", "content": "Answer in Czech.", "observed_at": datetime.now(UTC), "activated_at": None}],
    )
    session = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4()), agent_id=agent["id"]
    )

    before = _archive_members(session, owner)
    assert ARCNAME not in before and ".claude/rules/agent_memory.md" not in before

    _memory_available(monkeypatch)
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

    _memory_available(monkeypatch)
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

    _memory_available(monkeypatch)
    configured = _archive_members(session, owner)
    assert b"planted" not in configured.get(ARCNAME, b"")

    co_session = SimpleNamespace(**{**vars(session), "is_co_session": True})
    assert ARCNAME not in _archive_members(co_session, owner)


def test_another_users_default_agent_gets_no_rule_file_in_the_built_archive(seeded_app, monkeypatch):
    import uuid

    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo, users_repo

    _memory_available(monkeypatch)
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


def _memory_available(monkeypatch):
    monkeypatch.setattr(kai_mod, "_chat_user_memory_available", lambda: True)
    monkeypatch.setattr(um, "chat_user_memory_available", lambda: True)
