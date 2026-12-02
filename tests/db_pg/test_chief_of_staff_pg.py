from __future__ import annotations

import json

import pytest

from tests.db_pg.test_agent_share_approval_pg import _auth, _make_owner_and_group, _pg_client

pytestmark = pytest.mark.pg_only


def _switches(monkeypatch, *on: str) -> None:
    from app import switches
    from src.chief_of_staff import provisioning

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in on else real(name))
    monkeypatch.setattr(provisioning, "_chat_runtime_on", lambda: True)


def test_off_answers_disabled(tmp_path, monkeypatch, pg_engine):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "chief_of_staff" else real(name))
    client, _ = _pg_client(tmp_path, monkeypatch, pg_engine)
    tokens = _make_owner_and_group()
    resp = client.get("/api/v1/me/chief-of-staff", headers=_auth(tokens["owner_token"]))
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "chief_of_staff_disabled"


def test_the_default_agent_becomes_the_chief_of_staff_and_absorbs_the_old_one(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff", "agent_conversations")
    client, _ = _pg_client(tmp_path, monkeypatch, pg_engine)
    tokens = _make_owner_and_group()
    import sqlalchemy as sa

    from app.chat.types import Surface
    from src.chief_of_staff.provisioning import default_craft, ensure_chief_of_staff
    from src.corporate_memory.scope import MemoryReader
    from src.db_pg import get_engine
    from src.repositories import (
        agent_conversation_repo,
        agent_schedules_repo,
        agent_settings_versions_repo,
        agents_repo,
        chat_session_repo,
        memory_notes_repo,
        personal_agents_repo,
        standing_instructions_repo,
    )

    agents_repo().create(
        id="ag-old-cos",
        owner_user_id="owner1",
        name="Chief of Staff",
        slug="chief-of-staff",
        status="ready",
        system_prompt="Always answer in Czech.",
        tone="warm and direct",
    )
    with get_engine().begin() as conn:
        personal_agents_repo().insert(conn, "owner1", "ag-old-cos")
    agent_settings_versions_repo().set_priorities("ag-old-cos", "1. Hiring\n2. Q4 plan")
    personal_agents_repo().set_about("owner1", "I lead the data team.")
    home, _ = agent_conversation_repo().ensure_main(user_email="owner@test.com", agent_id="ag-old-cos")
    plain = chat_session_repo().create_session(user_email="owner@test.com", surface=Surface.WEB, agent_id="ag-old-cos")
    agent_schedules_repo().create(
        id="s-brief", agent_id="ag-old-cos", name="Morning brief", schedule="daily 08:00", prompt="Brief me."
    )
    reader = MemoryReader.notebook_of_agent("ag-old-cos")
    for n, text in enumerate(("Q4 plan is due on Friday.", "Dana runs the finance team.")):
        memory_notes_repo().create(
            id=f"note-{n}",
            scope="agent:ag-old-cos/user:owner1",
            content=text,
            status="active",
            created_by="owner1",
            reader=reader,
        )
    memory_notes_repo().create(
        id="note-mine",
        scope="user:owner1",
        content="Dana runs the finance team.",
        status="active",
        created_by="owner1",
        reader=MemoryReader.notebook_of_user("owner1"),
    )

    default_id = agents_repo().get_or_create_default("owner1")["id"]
    for schedule_id, name in (("s-own", "Morning brief"), ("s-own-2", "Morning brief (Chief of Staff)")):
        agent_schedules_repo().create(
            id=schedule_id, agent_id=default_id, name=name, schedule="daily 07:00", prompt="Mine."
        )
    with get_engine().begin() as conn:
        for statement in (
            "INSERT INTO chat_channels (id, name, agent_id, created_by_user_id) "
            "VALUES ('ch-1', 'Team', 'ag-old-cos', 'owner1')",
            "INSERT INTO artifacts (id, share_id, owner_user_id, title, chat_agent_id, expiry_reminder_agent_id) "
            "VALUES ('art-1', 'share-1', 'owner1', 'Plan', 'ag-old-cos', 'ag-old-cos')",
            "INSERT INTO artifact_agent_content_grants (artifact_id, agent_id, granted_by) "
            "VALUES ('art-1', 'ag-old-cos', 'owner1')",
            "INSERT INTO user_agent_approval_levels (user_id, agent_id, level) "
            "VALUES ('owner1', 'ag-old-cos', 'everything')",
            "INSERT INTO agent_responsibilities (agent_id, position, text) VALUES "
            "(:default, 1, 'Keep the inbox at zero'), ('ag-old-cos', 1, 'Prepare the Monday brief')",
            "INSERT INTO agent_exchange_policies (owner_user_id, agent_id) VALUES ('owner1', 'ag-old-cos')",
            "INSERT INTO agent_webhooks (id, agent_id, owner_user_id, url, secret) "
            "VALUES ('wh-1', 'ag-old-cos', 'owner1', 'https://hooks.example.com/x', 'whsec')",
            "INSERT INTO wallets (id, address, network, chain_id, asset) "
            "VALUES ('w-1', '0xabc', 'base-sepolia', 84532, '0xdef')",
            "INSERT INTO spending_mandates (id, wallet_id, funding_user_id, agent_id, task, amount_atomic, expires_at) "
            "VALUES ('m-1', 'w-1', 'owner1', 'ag-old-cos', 'Buy reports', 1000, now() + interval '30 days')",
            "INSERT INTO agent_tasks (id, agent_id, owner_user_id, subject_id, subject_label, topic_session_id, "
            "origin_prompt, state) VALUES "
            "('t-kept', :default, 'owner1', 'dana', 'Dana', :topic, 'Ask Dana.', 'queued'), "
            "('t-clash', 'ag-old-cos', 'owner1', 'dana', 'Dana', :topic, 'Ask Dana.', 'queued'), "
            "('t-moves', 'ag-old-cos', 'owner1', 'petr', 'Petr', :topic, 'Ask Petr.', 'queued')",
        ):
            conn.execute(sa.text(statement), {"default": default_id, "topic": plain.id})

    headers = _auth(tokens["owner_token"])
    mine = client.get("/api/v1/me/chief-of-staff", headers=headers)
    assert mine.status_code == 200, mine.text
    default = agents_repo().get_or_create_default("owner1")
    assert mine.json()["id"] == default["id"]
    assert mine.json()["about"] == "I lead the data team."

    binding = personal_agents_repo().get("owner1")
    assert (binding["agent_id"], binding["merged_agent_id"]) == (default["id"], "ag-old-cos")
    assert agents_repo().get_by_id("ag-old-cos")["deleted_at"] is not None
    moved_home = chat_session_repo().get_session(home.id)
    assert (moved_home.agent_id, moved_home.agent_thread) == (default["id"], "main")
    assert moved_home.pinned_at is not None
    moved_plain = chat_session_repo().get_session(plain.id)
    assert (moved_plain.agent_id, moved_plain.agent_thread) == (default["id"], None)
    assert agent_schedules_repo().get_by_name(default["id"], "Morning brief")["id"] == "s-own"
    moved_brief = agent_schedules_repo().get_by_name(default["id"], "Morning brief (Chief of Staff 2)")
    assert (moved_brief["id"], moved_brief["home_session_id"]) == ("s-brief", home.id)
    assert agent_schedules_repo().get_by_name(default["id"], "Morning brief")["home_session_id"] is None
    notebook = memory_notes_repo().list(reader=MemoryReader.notebook_of_user("owner1"))
    active = sorted(n["content"] for n in notebook if n["status"] == "active")
    assert active == ["Dana runs the finance team.", "Q4 plan is due on Friday."]
    moved = standing_instructions_repo().list_active(default["id"], "owner1")
    assert [m["text"] for m in moved] == ["Always answer in Czech."]
    assert agents_repo().get_runnable_by_slug("owner1", "chief-of-staff")["id"] == default["id"]

    with get_engine().connect() as conn:
        on_default = {
            name: conn.execute(sa.text(query), {"default": default["id"]}).scalar()
            for name, query in {
                "channels": "SELECT count(*) FROM chat_channels WHERE agent_id = :default",
                "artifact": "SELECT count(*) FROM artifacts WHERE chat_agent_id = :default "
                "AND expiry_reminder_agent_id = :default",
                "content_grants": "SELECT count(*) FROM artifact_agent_content_grants WHERE agent_id = :default",
                "approval": "SELECT level FROM user_agent_approval_levels WHERE agent_id = :default",
                "exchange": "SELECT count(*) FROM agent_exchange_policies WHERE agent_id = :default",
                "webhooks": "SELECT count(*) FROM agent_webhooks WHERE agent_id = :default OR active",
                "mandates": "SELECT count(*) FROM spending_mandates WHERE agent_id = :default",
            }.items()
        }
        tasks = dict(conn.execute(sa.text("SELECT id, agent_id || ':' || state FROM agent_tasks")).all())
        duties = conn.execute(
            sa.text("SELECT position, text FROM agent_responsibilities WHERE agent_id = :default ORDER BY position"),
            {"default": default["id"]},
        ).all()
    assert on_default == {
        "channels": 1,
        "artifact": 1,
        "content_grants": 1,
        "approval": None,
        "exchange": 1,
        "webhooks": 0,
        "mandates": 1,
    }
    assert tasks == {
        "t-kept": f"{default['id']}:queued",
        "t-clash": "ag-old-cos:cancelled",
        "t-moves": f"{default['id']}:queued",
    }
    assert [tuple(row) for row in duties] == [(1, "Keep the inbox at zero"), (2, "Prepare the Monday brief")]

    from src.chief_of_staff.setup import _setup_started

    assert agent_settings_versions_repo().get_priorities(default["id"]) == "1. Hiring\n2. Q4 plan"
    merged_default = agents_repo().get_by_id(default["id"])
    assert merged_default["tone"] == "warm and direct"
    assert _setup_started(merged_default)

    craft = default_craft(merged_default)
    assert "You are the Chief of Staff of Owner (owner@test.com)" in craft
    assert "I lead the data team." in craft
    assert "Tone: warm and direct." in craft

    with get_engine().connect() as conn:
        merges = conn.execute(sa.text("SELECT params FROM audit_log WHERE action = 'chief_of_staff.merged'")).all()
    assert len(merges) == 1
    merge_params = merges[0][0] if isinstance(merges[0][0], dict) else json.loads(merges[0][0])
    assert merge_params["retired_agent_id"] == "ag-old-cos"
    assert "retired" not in merge_params["moved"]
    assert ensure_chief_of_staff("owner1")["id"] == default["id"]
    with get_engine().connect() as conn:
        again = conn.execute(sa.text("SELECT count(*) FROM audit_log WHERE action LIKE 'chief_of_staff.%'")).scalar()
    assert again == 1

    listed = chat_session_repo().list_sessions(
        "owner@test.com", hide_agent_threads=("main", "topic"), keep_main_of=default["id"]
    )
    assert [row.id for row in listed][:2] == [home.id, plain.id]


@pytest.mark.parametrize("default_main_has_messages", [False, True])
def test_the_chief_of_staff_main_replaces_an_existing_main_of_the_default(
    tmp_path, monkeypatch, pg_engine, default_main_has_messages
):
    _switches(monkeypatch, "chief_of_staff", "agent_conversations")
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from src.chief_of_staff.provisioning import ensure_chief_of_staff, home_route
    from src.db_pg import get_engine
    from src.personal_agent import conversation
    from src.repositories import (
        agent_conversation_repo,
        agent_schedules_repo,
        agents_repo,
        chat_message_repo,
        chat_session_repo,
        personal_agents_repo,
        users_repo,
    )

    monkeypatch.setattr(conversation, "_may_chat", lambda user_id: True)
    users_repo().update("owner1", onboarded=True)
    monkeypatch.delenv("AGNES_HOME_ROUTE", raising=False)
    agents_repo().create(id="ag-old-cos", owner_user_id="owner1", name="Chief of Staff", slug="chief-of-staff")
    with get_engine().begin() as conn:
        personal_agents_repo().insert(conn, "owner1", "ag-old-cos")
    cos_main, _ = agent_conversation_repo().ensure_main(user_email="owner@test.com", agent_id="ag-old-cos")
    chat_message_repo().append_message(session_id=cos_main.id, role="user", content="All my history.")
    default_id = agents_repo().get_or_create_default("owner1")["id"]
    old_main, _ = agent_conversation_repo().ensure_main(user_email="owner@test.com", agent_id=default_id)
    if default_main_has_messages:
        chat_message_repo().append_message(session_id=old_main.id, role="user", content="Hello default.")
    agent_schedules_repo().create(
        id="s-brief", agent_id="ag-old-cos", name="Morning brief", schedule="daily 08:00", prompt="Brief me."
    )

    assert ensure_chief_of_staff("owner1")["id"] == default_id

    home = chat_session_repo().get_session(cos_main.id)
    assert (home.agent_id, home.agent_thread, home.archived) == (default_id, "main", False)
    assert home.pinned_at is not None
    assert agent_conversation_repo().get_main("owner@test.com", default_id).id == cos_main.id
    former = chat_session_repo().get_session(old_main.id)
    assert (former.agent_id, former.agent_thread, former.pinned_at) == (default_id, None, None)
    assert former.archived is (not default_main_has_messages)
    assert agent_schedules_repo().get_by_name(default_id, "Morning brief")["home_session_id"] == cos_main.id
    assert home_route("owner1") == f"/chat?session={cos_main.id}"


def test_a_person_bound_without_a_chief_of_staff_gets_their_main_pinned(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff", "agent_conversations")
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from src.chief_of_staff.provisioning import ensure_chief_of_staff
    from src.repositories import agent_conversation_repo, agents_repo, chat_session_repo

    default_id = agents_repo().get_or_create_default("owner1")["id"]
    main, _ = agent_conversation_repo().ensure_main(user_email="owner@test.com", agent_id=default_id)
    assert chat_session_repo().get_session(main.id).pinned_at is None

    assert ensure_chief_of_staff("owner1")["id"] == default_id

    assert chat_session_repo().get_session(main.id).pinned_at is not None


def test_a_former_chief_of_staff_agent_key_cannot_read_a_plain_chat_of_the_default(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff", "agent_conversations")
    client, _ = _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from app.chat.types import Surface
    from src.chief_of_staff.provisioning import ensure_chief_of_staff
    from src.db_pg import get_engine
    from src.repositories import access_token_repo, agents_repo, chat_session_repo, personal_agents_repo
    from tests.db_pg.test_agent_run_transcript_pg import _mint_agent_pat

    agents_repo().create(id="ag-old-cos", owner_user_id="owner1", name="Chief of Staff", slug="chief-of-staff")
    with get_engine().begin() as conn:
        personal_agents_repo().insert(conn, "owner1", "ag-old-cos")
    key = _mint_agent_pat("owner1", "owner@test.com", "ag-old-cos")
    default = agents_repo().get_or_create_default("owner1")
    plain = chat_session_repo().create_session(user_email="owner@test.com", surface=Surface.WEB, agent_id=default["id"])

    assert ensure_chief_of_staff("owner1")["id"] == default["id"]

    keys = access_token_repo().list_for_agent("ag-old-cos", include_revoked=True)
    assert [(k["agent_id"], k["revoked_at"] is not None) for k in keys] == [("ag-old-cos", True)]
    resp = client.get(f"/api/v1/sessions/{plain.id}", headers=_auth(key))
    assert resp.status_code in (401, 403, 404), resp.text


def test_new_person_gets_their_default_and_the_audience_decides(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff")
    client, _ = _pg_client(tmp_path, monkeypatch, pg_engine)
    tokens = _make_owner_and_group(group_name="no-cos")
    from src.personal_agent import audience
    from src.repositories import agents_repo, personal_agents_repo

    mine = client.get("/api/v1/me/chief-of-staff", headers=_auth(tokens["grantee_token"]))
    assert mine.status_code == 200, mine.text
    assert mine.json()["id"] == agents_repo().get_or_create_default("grantee1")["id"]
    assert mine.json()["name"] == "Agnes"
    assert personal_agents_repo().get("grantee1")["agent_id"] == mine.json()["id"]

    real = audience.setting
    monkeypatch.setattr(audience, "setting", lambda key: ["no-cos"] if key == "exclude_groups" else real(key))
    excluded = client.get("/api/v1/me/chief-of-staff", headers=_auth(tokens["owner_token"]))
    assert excluded.status_code == 409
    assert excluded.json()["detail"]["code"] == "chief_of_staff_not_available"


def test_landing_is_onboarding_then_chat_unless_the_operator_set_a_home(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff")
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    monkeypatch.delenv("AGNES_HOME_ROUTE", raising=False)
    from app.auth._common import resolve_post_login_redirect
    from src.repositories import users_repo

    assert resolve_post_login_redirect("owner1") == "/home#connect"

    users_repo().update("owner1", onboarded=True)
    assert not resolve_post_login_redirect("owner1").startswith("/chat")

    from src.chief_of_staff import provisioning
    from src.personal_agent import conversation

    monkeypatch.setattr(conversation, "_may_chat", lambda user_id: True)
    assert resolve_post_login_redirect("owner1").startswith("/chat?session=")

    monkeypatch.setattr(provisioning, "_chat_runtime_on", lambda: False)
    assert not resolve_post_login_redirect("owner1").startswith("/chat")
    monkeypatch.setattr(provisioning, "_chat_runtime_on", lambda: True)

    monkeypatch.setenv("AGNES_HOME_ROUTE", "/catalog")
    assert resolve_post_login_redirect("owner1") == "/catalog"


def test_settings_keep_one_previous_version_and_empty_priorities_clear(tmp_path, monkeypatch, pg_engine):
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from src.repositories import agent_settings_versions_repo, agents_repo

    agents_repo().create(id="ag-self", owner_user_id="owner1", name="Self", slug="self", status="ready")
    repo = agent_settings_versions_repo()

    repo.save("ag-self", {"tone": "warm"}, by_user_id="owner1", reason="update")
    second = repo.save("ag-self", {"tone": "short"}, by_user_id="owner1", reason="update")
    latest = repo.get_latest("ag-self")
    assert latest["id"] == second["id"]
    assert latest["snapshot"] == {"tone": "short"}
    repo.delete(second["id"])
    assert repo.get_latest("ag-self") is None

    repo.set_priorities("ag-self", "1. Hiring\n2. Q4 plan")
    repo.set_priorities("ag-self", "1. Q4 plan")
    assert repo.get_priorities("ag-self") == "1. Q4 plan"
    repo.set_priorities("ag-self", "  ")
    assert repo.get_priorities("ag-self") == ""


def test_own_settings_see_an_instructions_change_and_a_failed_change_keeps_undo(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff")
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from datetime import UTC, datetime

    from app.api import agent_self_settings as own
    from src.repositories import agent_settings_versions_repo, agents_repo

    agents_repo().create(
        id="ag-own", owner_user_id="owner1", name="Own", slug="own", status="ready", system_prompt="Be brief."
    )
    before = own.own_settings_version("ag-own")
    agents_repo().update("ag-own", system_prompt="Answer in Czech.")
    assert own.own_settings_version("ag-own") != before
    assert "Answer in Czech." in own.own_settings_turn_note("ag-own")

    agent = own._with_priorities(agents_repo().get_by_id("ag-own"))
    agent_settings_versions_repo().save("ag-own", {"tone": "kept"}, by_user_id="owner1", reason="update")

    def broken(*_args, **_kwargs):
        raise RuntimeError("schedules store down")

    monkeypatch.setattr(own, "_replace_schedules", broken)
    with pytest.raises(RuntimeError):
        own._apply_keeping_undo(agent, "owner1", {"system_prompt": "Changed."}, [], datetime.now(UTC), reason="update")
    assert agents_repo().get_by_id("ag-own")["system_prompt"] == "Answer in Czech."
    assert agent_settings_versions_repo().get_latest("ag-own")["snapshot"] == {"tone": "kept"}

    def another_session_wins_then_broken(*_args, **_kwargs):
        agents_repo().update("ag-own", system_prompt="From the other session.")
        agent_settings_versions_repo().save("ag-own", {"tone": "theirs"}, by_user_id="owner1", reason="update")
        raise RuntimeError("schedules store down")

    monkeypatch.setattr(own, "_replace_schedules", another_session_wins_then_broken)
    agent = own._with_priorities(agents_repo().get_by_id("ag-own"))
    with pytest.raises(RuntimeError):
        own._apply_keeping_undo(agent, "owner1", {"system_prompt": "Mine."}, [], datetime.now(UTC), reason="update")
    assert agents_repo().get_by_id("ag-own")["system_prompt"] == "From the other session."
    assert agent_settings_versions_repo().get_latest("ag-own")["snapshot"] == {"tone": "theirs"}

    from fastapi import HTTPException

    from src.repositories.agent_schedules_pg import ScheduleConflict

    def collides(*_args, **_kwargs):
        raise ScheduleConflict("schedule_not_found")

    monkeypatch.setattr(own, "_replace_schedules", collides)
    agent = own._with_priorities(agents_repo().get_by_id("ag-own"))
    with pytest.raises(HTTPException) as refused:
        own._apply_keeping_undo(agent, "owner1", {"tone": "new"}, [], datetime.now(UTC), reason="update")
    assert refused.value.status_code == 409
    assert refused.value.detail["code"] == "own_settings_conflict"
    assert agents_repo().get_by_id("ag-own")["tone"] != "new"

    agents_repo().update("ag-own", system_prompt="")
    assert "Answer in Czech." not in own.own_settings_turn_note("ag-own")
    assert "no instructions" in own.own_settings_turn_note("ag-own")


def test_a_failed_setup_change_restores_only_rows_that_still_hold_what_it_wrote(tmp_path, monkeypatch, pg_engine):
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from src.repositories import agent_schedules_repo, agent_settings_versions_repo, agents_repo

    agents_repo().create(id="ag-cas", owner_user_id="owner1", name="Cas", slug="cas", status="ready")
    repo, schedules = agent_settings_versions_repo(), agent_schedules_repo()
    before = {"schedule": "every 1h", "prompt": "before", "enabled": True}
    mine = {"schedule": "every 2h", "prompt": "mine", "enabled": True}

    schedules.create(id="s-mine", agent_id="ag-cas", name="restored", **mine)
    repo.restore_schedule_if_unchanged("ag-cas", "restored", mine, before)
    assert schedules.get_by_name("ag-cas", "restored")["prompt"] == "before"

    schedules.create(id="s-theirs", agent_id="ag-cas", name="theirs", schedule="every 3h", prompt="theirs")
    repo.restore_schedule_if_unchanged("ag-cas", "theirs", mine, before)
    assert schedules.get_by_name("ag-cas", "theirs")["prompt"] == "theirs"

    schedules.create(id="s-new", agent_id="ag-cas", name="created", **mine)
    repo.restore_schedule_if_unchanged("ag-cas", "created", mine, None)
    assert schedules.get_by_name("ag-cas", "created") is None

    repo.restore_schedule_if_unchanged("ag-cas", "deleted", None, before)
    assert schedules.get_by_name("ag-cas", "deleted")["prompt"] == "before"

    zoned = {"schedule": "daily 09:00", "prompt": "before", "enabled": True, "timezone": "America/New_York"}
    converted = {"schedule": "daily 13:00", "prompt": "before", "enabled": True, "timezone": None}
    schedules.create(id="s-zoned", agent_id="ag-cas", name="zoned", **converted)
    repo.restore_schedule_if_unchanged("ag-cas", "zoned", converted, zoned)
    repo.restore_schedule_if_unchanged("ag-cas", "zoned-deleted", None, zoned)
    for name in ("zoned", "zoned-deleted"):
        row = schedules.get_by_name("ag-cas", name)
        assert (row["schedule"], row["timezone"]) == ("daily 09:00", "America/New_York")

    legacy = {"schedule": "daily 09:00", "prompt": "legacy", "enabled": True}
    schedules.create(id="s-legacy", agent_id="ag-cas", name="legacy", timezone="Europe/Paris", **legacy)
    repo.restore_schedule_if_unchanged("ag-cas", "legacy", legacy, zoned)
    row = schedules.get_by_name("ag-cas", "legacy")
    assert (row["prompt"], row["timezone"]) == ("before", "Europe/Paris")

    repo.set_priorities("ag-cas", "mine")
    repo.restore_priorities_if_unchanged("ag-cas", "mine", "before")
    assert repo.get_priorities("ag-cas") == "before"
    repo.set_priorities("ag-cas", "theirs")
    repo.restore_priorities_if_unchanged("ag-cas", "mine", "before")
    assert repo.get_priorities("ag-cas") == "theirs"


def test_new_own_routines_stop_at_the_limit_when_writers_race(tmp_path, monkeypatch, pg_engine):
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from concurrent.futures import ThreadPoolExecutor

    from fastapi import HTTPException

    from app.api.agent_schedules import MAX_SCHEDULES_PER_AGENT, _create_own_routine
    from src.repositories import agent_schedules_repo, agents_repo

    agents_repo().create(id="ag-cap", owner_user_id="owner1", name="Cap", slug="cap", status="ready")
    routine = {"schedule": "every 1h", "prompt": "x", "enabled": False}
    for n in range(MAX_SCHEDULES_PER_AGENT - 1):
        _create_own_routine("ag-cap", f"s-{n}", f"routine {n}", **routine)

    def race(n: int) -> int:
        try:
            _create_own_routine("ag-cap", f"race-{n}", f"race {n}", **routine)
        except HTTPException as refused:
            return refused.status_code
        return 201

    with ThreadPoolExecutor(6) as pool:
        outcomes = sorted(pool.map(race, range(6)))

    assert outcomes == [201, 400, 400, 400, 400, 400]
    assert agent_schedules_repo().count_for_agent("ag-cap") == MAX_SCHEDULES_PER_AGENT


def test_the_chief_of_staff_carries_the_craft_only_while_agent_chat_setup_is_on(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff", "agent_conversations", "agent_chat_setup")
    client, _ = _pg_client(tmp_path, monkeypatch, pg_engine)
    tokens = _make_owner_and_group()
    from app import switches
    from src.agent_craft import craft_text
    from src.chief_of_staff.making import SECTION_TITLE
    from src.chief_of_staff.provisioning import default_craft
    from src.repositories import agents_repo

    mine = client.get("/api/v1/me/chief-of-staff", headers=_auth(tokens["owner_token"]))
    assert mine.status_code == 200, mine.text
    agent = agents_repo().get_by_id(mine.json()["id"])
    on = default_craft(agent)
    assert SECTION_TITLE in on and craft_text() in on

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name != "agent_chat_setup" and real(name))
    off = default_craft(agent)
    assert off and SECTION_TITLE not in off and craft_text() not in off


def test_a_home_made_outside_sign_in_is_pinned_and_listed_on_the_chats_page(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff", "agent_conversations")
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from types import SimpleNamespace

    from app.services.chats_list import build_chat_rows
    from src.chief_of_staff.provisioning import ensure_chief_of_staff
    from src.repositories import agent_conversation_repo, agents_repo, chat_session_repo, users_repo

    default_id = ensure_chief_of_staff("owner1")["id"]
    named = "ag-named"
    agents_repo().create(id=named, owner_user_id="owner1", name="Helper", slug="helper")
    home, created = agent_conversation_repo().ensure_main(user_email="owner@test.com", agent_id=default_id)
    other, _ = agent_conversation_repo().ensure_main(user_email="owner@test.com", agent_id=named)
    assert created and home.pinned_at is not None and other.pinned_at is None

    chat_session_repo().set_pinned(home.id, False)
    agent_conversation_repo().ensure_main(user_email="owner@test.com", agent_id=default_id)
    assert chat_session_repo().get_session(home.id).pinned_at is None

    app = SimpleNamespace(state=SimpleNamespace(chat_repo=chat_session_repo()))
    rows = build_chat_rows(app, users_repo().get_by_id("owner1"))
    assert [(row["id"], row["home"]) for row in rows] == [(home.id, True)]


def test_cli_chat_reaches_the_home_with_agent_conversations_off(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff", "agent_profiles")
    from app import switches

    on = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "agent_conversations" else on(name))
    client, _ = _pg_client(tmp_path, monkeypatch, pg_engine)
    tokens = _make_owner_and_group()
    from app.api import agent_conversations
    from src.chief_of_staff.provisioning import ensure_chief_of_staff
    from src.repositories import agents_repo

    monkeypatch.setattr(agent_conversations, "can_access", lambda *args: True)
    headers = _auth(tokens["owner_token"])
    default = ensure_chief_of_staff("owner1")
    agents_repo().create(id="ag-named", owner_user_id="owner1", name="Helper", slug="helper")

    home = client.get(f"/api/v1/agents/{default['slug']}/conversation", headers=headers)
    assert home.status_code == 404 and home.json()["detail"]["code"] == "conversation_not_found", home.text
    named = client.get("/api/v1/agents/helper/conversation", headers=headers)
    assert named.status_code == 409 and named.json()["detail"]["code"] == "agent_conversations_disabled"
    rail = client.get("/api/v1/agent-conversations", headers=headers)
    assert rail.status_code == 409
    from tests.db_pg.test_agent_run_transcript_pg import _mint_agent_pat

    key = _mint_agent_pat("owner1", "owner@test.com", "ag-named")
    keyed = client.get("/api/v1/agents/helper/conversation", headers=_auth(key))
    assert keyed.status_code == 409 and keyed.json()["detail"]["code"] == "agent_conversations_disabled", keyed.text


def _retired_chief_of_staff() -> str:
    from src.db_pg import get_engine
    from src.repositories import agents_repo, personal_agents_repo

    agents_repo().create(id="ag-old-cos", owner_user_id="owner1", name="Chief of Staff", slug="chief-of-staff")
    with get_engine().begin() as conn:
        personal_agents_repo().insert(conn, "owner1", "ag-old-cos")
    return str(agents_repo().get_or_create_default("owner1")["id"])


def test_a_credential_of_the_former_chief_of_staff_still_opens_on_the_default(tmp_path, monkeypatch, pg_engine):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _switches(monkeypatch, "chief_of_staff")
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from src.chief_of_staff.provisioning import ensure_chief_of_staff
    from src.repositories import agent_credentials_repo

    default_id = _retired_chief_of_staff()
    agent_credentials_repo().upsert("ag-old-cos", "git", "github.com", "ghp-secret", actor_id="owner1")

    assert ensure_chief_of_staff("owner1")["id"] == default_id

    assert agent_credentials_repo().get_secret(default_id, "git", "github.com") == "ghp-secret"
    assert agent_credentials_repo().get_secret("ag-old-cos", "git", "github.com") is None


def test_an_open_task_of_the_former_chief_of_staff_still_delivers_into_its_topic(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff", "agent_conversations")
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    import sqlalchemy as sa

    from src.chief_of_staff.provisioning import ensure_chief_of_staff
    from src.db_pg import get_engine
    from src.repositories import agent_conversation_repo

    default_id = _retired_chief_of_staff()
    conversations = agent_conversation_repo()
    main, _ = conversations.ensure_main(user_email="owner@test.com", agent_id="ag-old-cos")
    topic = conversations.create_topic(
        session_id="topic-report",
        main_session_id=main.id,
        user_email="owner@test.com",
        agent_id="ag-old-cos",
        title="Report",
        created_by="owner1",
        limit=10,
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agent_tasks (id, agent_id, owner_user_id, subject_id, subject_label, topic_session_id, "
                "origin_prompt, state) VALUES ('t-report', 'ag-old-cos', 'owner1', 'report', 'Report', :topic, "
                "'Prepare the report.', 'queued')"
            ),
            {"topic": topic.id},
        )

    assert ensure_chief_of_staff("owner1")["id"] == default_id

    with get_engine().begin() as conn:
        post = conversations.append_agent_post(conn, session_id=topic.id, content="Done.", client_msg_id="final-1")
        task_agent = conn.execute(sa.text("SELECT agent_id FROM agent_tasks WHERE id = 't-report'")).scalar()
    assert post.message.content == "Done."
    assert task_agent == default_id


def test_a_channel_seat_of_the_former_chief_of_staff_answers_on_the_default(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff")
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    import sqlalchemy as sa

    from src.chief_of_staff.provisioning import ensure_chief_of_staff
    from src.db_pg import get_engine
    from src.repositories import chat_channel_repo
    from src.repositories.chat_channels_pg import seat_email

    default_id = _retired_chief_of_staff()
    with get_engine().begin() as conn:
        for statement in (
            "INSERT INTO chat_channels (id, name, agent_id, created_by_user_id) "
            "VALUES ('ch-1', 'Team', 'ag-old-cos', 'owner1')",
            "INSERT INTO chat_channel_threads (id, channel_id, title, started_by_user_id) "
            "VALUES ('th-1', 'ch-1', 'Plan', 'owner1')",
            "INSERT INTO chat_sessions (id, user_email, surface, started_at, message_count, archived, agent_id, "
            "delegation_depth, agent_thread, origin, memory_off, channel_thread_id) VALUES "
            "('seat-old', :email, 'channel', now(), 0, TRUE, 'ag-old-cos', 0, 'channel', 'channel', TRUE, 'th-1'), "
            "('seat-1', :email, 'channel', now(), 0, FALSE, 'ag-old-cos', 0, 'channel', 'channel', TRUE, 'th-1')",
        ):
            conn.execute(sa.text(statement), {"email": seat_email("ch-1")})

    assert ensure_chief_of_staff("owner1")["id"] == default_id

    assert chat_channel_repo().seat_session_id("th-1") == "seat-1"
    with get_engine().connect() as conn:
        seats = dict(
            conn.execute(sa.text("SELECT id, agent_id FROM chat_sessions WHERE channel_thread_id = 'th-1'")).all()
        )
    assert seats == {"seat-1": default_id, "seat-old": "ag-old-cos"}
