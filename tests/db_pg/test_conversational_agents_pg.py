from __future__ import annotations

import pytest

from tests.db_pg.test_agent_schedule_proposals_pg import OWNER, _auth, _live_turn
from tests.db_pg.test_agent_schedule_proposals_pg import world as _schedule_world

schedule_world = _schedule_world

pytestmark = pytest.mark.pg_only

PATH = "/api/v1/conversational-agents"
BODY = {"key": "invoice-helper", "name": "Invoice Helper", "instructions": "Check invoices and explain late payments."}


@pytest.fixture
def creation_world(schedule_world, monkeypatch):
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
    schedule_world.flags["agent_chat_setup"] = True
    return schedule_world


def _create(world, session, **changes):
    from app.api.broker import _mint_identity_jwt

    return world.client.post(PATH, headers=_auth(_mint_identity_jwt(session.id)), json={**BODY, **changes})


@pytest.mark.parametrize("source_mode", ["selected", "all"])
def test_human_chat_creates_scoped_persistent_agent_and_retry_returns_same_conversation(creation_world, source_mode):
    from src.repositories import (
        agent_conversation_repo,
        agents_repo,
        memory_domains_repo,
        resource_grants_repo,
        user_groups_repo,
    )

    world = creation_world
    domain = memory_domains_repo().create(
        name="Invoices", slug="invoices", description=None, icon=None, color=None, created_by="admin1"
    )
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    resource_grants_repo().create(everyone["id"], "memory_domain", domain, assigned_by="admin1")
    agents_repo().update(
        world.agent_id, **{f"{axis}_mode": source_mode for axis in ("plugins", "connections", "tables", "memory")}
    )
    if source_mode == "selected":
        agents_repo().set_scope(world.agent_id, [("memory_domain", domain)], granted_by="owner1")
    source_scope = agents_repo().get_scope(world.agent_id)
    session = _live_turn(world)
    created = _create(world, session, knowledge=[domain])
    assert created.status_code == 201, created.text
    body = created.json()
    agent = agents_repo().get_by_id(body["agent_id"])
    assert agent["owner_user_id"] == "owner1"
    assert agent["name"] == BODY["name"] and agent["status"] == "ready"
    assert agent["system_prompt"] == BODY["instructions"]
    assert {agent[f"{axis}_mode"] for axis in ("plugins", "connections", "tables", "memory")} == {"selected"}
    assert [(r["item_type"], r["item_id"], r["granted_by"]) for r in agents_repo().get_scope(agent["id"])] == [
        ("memory_domain", domain, "owner1")
    ]
    conversation = agent_conversation_repo().get_main(OWNER, agent["id"])
    assert agents_repo().get_scope(world.agent_id) == source_scope
    assert conversation.id == body["conversation_id"]
    assert body["url"] == f"/chat?session={conversation.id}"
    replayed = _create(world, session, knowledge=[domain])
    assert replayed.status_code == 200, replayed.text
    assert replayed.json() == {**body, "created": False}
    assert (
        _create(
            world,
            session,
            instructions="Different responsibility",
            knowledge=[domain],
        ).status_code
        == 409
    )


@pytest.mark.parametrize("interruption", ["validation", "scope", "conversation", "receipt"])
def test_interrupted_creation_resumes_same_agent_and_conversation(creation_world, monkeypatch, interruption):
    from fastapi import HTTPException

    from app.api import agents_builder_shared, conversational_agents
    from src.repositories import agent_conversation_repo, agents_repo, idempotency_repo

    world = creation_world
    session = _live_turn(world)
    before = {agent["id"] for agent in agents_repo().list_for_user("owner1")}
    if interruption == "validation":
        target = conversational_agents
        name = "create_agent_profile"
    elif interruption == "scope":
        target = agents_builder_shared
        name = "_sync_builder_scope"
    elif interruption == "conversation":
        target = type(agent_conversation_repo())
        name = "ensure_main"
    else:
        target = type(idempotency_repo())
        name = "fulfill"
    original = getattr(target, name)
    attempts = 0

    def interrupted(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            if interruption == "conversation":
                original(*args, **kwargs)
            raise HTTPException(status_code=422 if interruption == "validation" else 503, detail="interrupted")
        return original(*args, **kwargs)

    monkeypatch.setattr(target, name, interrupted)
    failed = _create(world, session)
    assert failed.status_code == (422 if interruption == "validation" else 503), failed.text
    partial = [agent for agent in agents_repo().list_for_user("owner1") if agent["id"] not in before]
    assert len(partial) == (0 if interruption in ("validation", "scope") else 1)
    if partial:
        assert partial[0]["status"] == ("ready" if interruption == "receipt" else "draft")
    conflict = _create(world, session, instructions="Changed responsibility")
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "idempotency_conflict"
    completed = _create(world, session)
    assert completed.status_code in (200, 201), completed.text
    result = completed.json()
    created = [agent for agent in agents_repo().list_for_user("owner1") if agent["id"] not in before]
    assert len(created) == 1 and created[0]["id"] == result["agent_id"] and created[0]["status"] == "ready"
    if partial:
        assert created[0]["id"] == partial[0]["id"]
    conversation = agent_conversation_repo().get_main(OWNER, result["agent_id"])
    assert result["conversation_id"] == conversation.id
    replayed = _create(world, session)
    assert replayed.status_code == 200 and replayed.json() == {**result, "created": False}


def test_legacy_interrupted_creation_exposes_owned_conflict_without_overwriting_profile(creation_world):
    import hashlib
    import json
    from uuid import uuid4

    from app.api.conversational_agents import ConversationalAgentRequest, _human_owner
    from src.repositories import agent_conversation_repo, agents_repo, idempotency_repo

    world = creation_world
    session = _live_turn(world)
    _, witness = _human_owner((session.id, "owner1", OWNER))
    operation = hashlib.sha256(
        json.dumps([session.id, witness["source_message_id"], BODY["key"]], separators=(",", ":")).encode()
    ).hexdigest()
    request_hash = hashlib.sha256(
        ConversationalAgentRequest(**BODY).model_dump_json(exclude_unset=True).encode()
    ).hexdigest()
    assert idempotency_repo().reserve("conversational-agent:" + operation, "owner1", world.agent_id, request_hash)
    existing = str(uuid4())
    agents_repo().create(
        id=existing,
        owner_user_id="owner1",
        slug="chat-" + operation[:20],
        name="Edited agent",
        system_prompt="Keep this later edit",
        status="ready",
        plugins_mode="selected",
        connections_mode="selected",
        tables_mode="selected",
        memory_mode="selected",
        graph_mode="none",
    )
    conversation, _ = agent_conversation_repo().ensure_main(user_email=OWNER, agent_id=existing)
    replayed = _create(world, session)
    assert replayed.status_code == 409, replayed.text
    assert replayed.json()["detail"] == {"code": "creation_requires_recovery", "agent_id": existing}
    agent = agents_repo().get_by_id(existing)
    assert (agent["name"], agent["system_prompt"], agent["status"]) == ("Edited agent", "Keep this later edit", "ready")
    assert agent_conversation_repo().get_main(OWNER, existing).id == conversation.id
    repeated = _create(world, session)
    assert repeated.status_code == 409 and repeated.json() == replayed.json()


def test_resume_after_the_profile_was_written_keeps_the_owners_edits(creation_world, monkeypatch):
    from fastapi import HTTPException

    from src.repositories import agent_conversation_repo, agents_repo

    world = creation_world
    session = _live_turn(world)
    repo_type = type(agent_conversation_repo())
    original = repo_type.ensure_main

    def interrupted(*args, **kwargs):
        raise HTTPException(status_code=503, detail="interrupted")

    monkeypatch.setattr(repo_type, "ensure_main", interrupted)
    assert _create(world, session).status_code == 503
    monkeypatch.setattr(repo_type, "ensure_main", original)
    draft = next(agent for agent in agents_repo().list_for_user("owner1") if agent["status"] == "draft")
    agents_repo().update(draft["id"], name="Owner's own name", system_prompt="Owner's own instructions")
    resumed = _create(world, session)
    assert resumed.status_code == 200, resumed.text
    agent = agents_repo().get_by_id(draft["id"])
    assert (agent["name"], agent["system_prompt"], agent["status"]) == (
        "Owner's own name",
        "Owner's own instructions",
        "ready",
    )


@pytest.mark.parametrize("kind", ["delegated", "co-session", "scheduled", "no-turn", "api"])
def test_unattended_or_shared_turn_cannot_create_agent(creation_world, kind):
    from src.repositories import agent_runs_repo, chat_session_repo

    world = creation_world
    extra = {"delegated_from": "parent-chat"} if kind == "delegated" else {}
    session = _live_turn(world, surface="api" if kind == "api" else "web", **extra)
    if kind == "co-session":
        import sqlalchemy as sa

        from src.db_pg import get_engine
        from src.repositories import chat_session_participants_repo

        with get_engine().begin() as conn:
            conn.execute(sa.text("UPDATE chat_sessions SET is_co_session = TRUE WHERE id = :id"), {"id": session.id})
        participants = chat_session_participants_repo()
        participants.add_session_participant(session_id=session.id, user_email=OWNER, user_id="owner1", role="owner")
        participants.add_session_participant(
            session_id=session.id, user_email="grantee@test.com", user_id="grantee1", role="driver"
        )
    if kind == "scheduled":
        agent_runs_repo().open_run(
            id="scheduled-run",
            agent_id=world.agent_id,
            owner_user_id="owner1",
            prompt="Check invoices",
            session_id=session.id,
            status="running",
            trigger_kind="schedule",
        )
    if kind == "no-turn":
        from app.chat.types import Surface

        session = chat_session_repo().create_session(user_email=OWNER, agent_id=world.agent_id, surface=Surface.WEB)
    response = _create(world, session)
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] in {"human_turn_required", "not_your_agent", "post_requires_single_driver"}


@pytest.mark.parametrize("admin", [False, True])
def test_requested_scope_outside_human_grants_is_refused_before_creation(creation_world, admin):
    from src.repositories import (
        agents_repo,
        mcp_sources_repo,
        memory_domains_repo,
        tool_registry_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    world = creation_world
    if admin:
        group = next(g for g in user_groups_repo().list_all() if g["name"] == "Admin")
        user_group_members_repo().add_member("owner1", group["id"], source="admin", added_by="admin1")
    private = memory_domains_repo().create(
        name="Private", slug="private", description=None, icon=None, color=None, created_by="admin1"
    )
    mcp_sources_repo().upsert(
        id="private-source", name="Private source", transport="http", url="https://example.com/mcp"
    )
    tool_registry_repo().upsert(
        tool_id="private-read",
        source_id="private-source",
        original_name="read",
        exposed_name="private_read",
        mode="passthrough",
    )
    session = _live_turn(world)
    before = {a["id"] for a in agents_repo().list_for_user("owner1")}
    denied = _create(world, session, knowledge=[private])
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "scope_item_not_accessible"
    assert {a["id"] for a in agents_repo().list_for_user("owner1")} == before
    unknown = _create(world, session, connections=["private-source"])
    assert unknown.status_code == 403, unknown.text
    assert unknown.json()["detail"]["code"] == "scope_item_not_accessible"


def test_creation_requires_current_human_turn_and_enabled_feature(creation_world):
    world = creation_world
    direct = world.client.post(PATH, json=BODY, headers=_auth(world.owner))
    assert direct.status_code == 403, direct.text
    assert direct.json()["detail"]["code"] == "post_requires_agent_session"
    session = _live_turn(world)
    forged = _create(world, session, owner_user_id="admin1", tables_mode="all")
    assert forged.status_code == 422, forged.text
    assert {error["loc"][-1] for error in forged.json()["detail"]} == {"owner_user_id", "tables_mode"}
    world.flags["agent_chat_setup"] = False
    off = _create(world, session)
    assert off.status_code == 404, off.text
    assert off.json()["detail"]["code"] == "agent_chat_setup_disabled"


def test_a_name_comes_from_the_stated_purpose_and_a_generated_one_only_without_context(creation_world):
    from app.api.broker import _mint_identity_jwt
    from src.agent_chat_setup.names import GENERATED_AGENT_NAMES
    from src.repositories import agents_repo

    world = creation_world
    session = _live_turn(world, surface="slack_dm")

    headers = _auth(_mint_identity_jwt(session.id))
    purpose_only = world.client.post(
        PATH, headers=headers, json={"key": "invoices", "instructions": "Summarise new invoices."}
    )
    assert purpose_only.status_code == 422, purpose_only.text
    assert purpose_only.json()["detail"]["code"] == "name_from_purpose_required"
    created = world.client.post(PATH, headers=headers, json={"key": "helper", "name": " "})
    assert created.status_code == 201, created.text
    agent = agents_repo().get_by_id(created.json()["agent_id"])
    assert agent["name"] in GENERATED_AGENT_NAMES and agent["status"] == "ready"
    assert not agent["system_prompt"]
    replayed = world.client.post(PATH, headers=headers, json={"key": "helper", "name": " "})
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["name"] == agent["name"]


@pytest.mark.parametrize("axis", ["knowledge", "plugins", "connections", "template"])
def test_source_agent_cannot_create_a_target_beyond_its_own_authority(creation_world, axis):
    from src.repositories import (
        agents_repo,
        data_packages_repo,
        mcp_sources_repo,
        memory_domains_repo,
        resource_grants_repo,
        tool_registry_repo,
        user_groups_repo,
    )

    world = creation_world
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    if axis == "connections":
        item_type, item_id = "connection", "finance-source"
        mcp_sources_repo().upsert(id=item_id, name="Finance source", transport="http", url="https://example.com/mcp")
        tool_registry_repo().upsert(
            tool_id="finance-read",
            source_id=item_id,
            original_name="read",
            exposed_name="finance_read",
            mode="passthrough",
        )
        tool_registry_repo().add_grant("finance-read", everyone["id"])
    elif axis == "plugins":
        item_type, item_id = "plugin", "finance-plugin"
        resource_grants_repo().create(everyone["id"], "marketplace_plugin", item_id, assigned_by="admin1")
    else:
        item_type = "data_package" if axis == "template" else "memory_domain"
        repo = data_packages_repo() if axis == "template" else memory_domains_repo()
        item_id = repo.create(
            name="Finance", slug="finance", description=None, icon=None, color=None, created_by="admin1"
        )
        resource_grants_repo().create(everyone["id"], item_type, item_id, assigned_by="admin1", requirement="required")
    agents_repo().update(
        world.agent_id, **{f"{name}_mode": "selected" for name in ("plugins", "connections", "tables", "memory")}
    )
    session = _live_turn(world)
    terms = {"template_entity_id": "builtin:month-end-close-check"} if axis == "template" else {axis: [item_id]}
    before = {row["id"] for row in agents_repo().list_for_user("owner1")}
    refused = _create(world, session, **terms)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "scope_item_not_accessible"
    assert {row["id"] for row in agents_repo().list_for_user("owner1")} == before
    agents_repo().set_scope(world.agent_id, [(item_type, item_id)], granted_by="owner1")
    if axis == "connections":
        from src.repositories import agent_action_policy_repo

        mcp_sources_repo().upsert(
            id=item_id, name="Finance source", transport="http", url="https://example.com/mcp", scope="per_user"
        )
        agent_action_policy_repo().replace(world.agent_id, {"other-write": {}}, "owner1")
        uncovered = _create(world, session, key="connection-outside-source-policy", **terms)
        assert uncovered.status_code == 403, uncovered.text
        assert uncovered.json()["detail"]["code"] == "scope_item_not_accessible"
        agent_action_policy_repo().replace(world.agent_id, {"finance-read": {}, "other-write": {}}, "owner1")
    allowed = _create(world, session, key="allowed-after-source-grant", **terms)
    assert allowed.status_code == 201, allowed.text
    assert [(row["item_type"], row["item_id"]) for row in agents_repo().get_scope(allowed.json()["agent_id"])] == [
        (item_type, item_id)
    ]
    if axis == "connections":
        assert agent_action_policy_repo().policy_for_agent(allowed.json()["agent_id"]) == {"finance-read": {}}


def test_undo_in_chat_deletes_an_untouched_agent_and_refuses_one_in_use(creation_world):
    from app.api.broker import _mint_identity_jwt
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_channel_repo, chat_message_repo, chat_session_repo

    world = creation_world

    def undo(agent_id):
        session = _live_turn(world)
        return world.client.post(
            f"{PATH}/{agent_id}/undo-in-chat", headers=_auth(_mint_identity_jwt(session.id)), json={}
        )

    fresh = _create(world, _live_turn(world), key="fresh-helper").json()
    undone = undo(fresh["agent_id"])
    assert undone.status_code == 200, undone.text
    assert undone.json() == {"agent_id": fresh["agent_id"], "undone": True}
    assert agents_repo().get_by_id(fresh["agent_id"])["deleted_at"] is not None

    used = _create(world, _live_turn(world), key="used-helper").json()
    chat_message_repo().append_message(
        session_id=used["conversation_id"], role="user", content="hello", sender_email=OWNER
    )
    refused = undo(used["agent_id"])
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "agent_in_use"
    assert agents_repo().get_by_id(used["agent_id"])["deleted_at"] is None

    in_channel = _create(world, _live_turn(world), key="channel-helper").json()
    grantee_session = chat_session_repo().create_session(
        user_email="grantee@test.com", surface=Surface.WEB, agent_id=in_channel["agent_id"]
    )
    chat_message_repo().append_message(
        session_id=grantee_session.id, role="user", content="hi", sender_email="grantee@test.com"
    )
    used_by_grantee = undo(in_channel["agent_id"])
    assert used_by_grantee.status_code == 409 and used_by_grantee.json()["detail"]["code"] == "agent_in_use"

    assigned = _create(world, _live_turn(world), key="assigned-helper").json()
    chat_channel_repo().create_channel(
        name="Empty", description="", agent_id=assigned["agent_id"], created_by_user_id="owner1", scope_items=[]
    )
    in_empty_channel = undo(assigned["agent_id"])
    assert in_empty_channel.status_code == 409 and in_empty_channel.json()["detail"]["code"] == "agent_in_use"
    assert agents_repo().get_by_id(assigned["agent_id"])["deleted_at"] is None

    kept = _create(world, _live_turn(world), key="kept-helper").json()
    shared_turn = _live_turn(world, email="grantee@test.com", user_id="grantee1")
    from_shared = world.client.post(
        f"{PATH}/{kept['agent_id']}/undo-in-chat", headers=_auth(_mint_identity_jwt(shared_turn.id)), json={}
    )
    assert from_shared.status_code == 403 and from_shared.json()["detail"]["code"] == "not_your_agent"
    assert agents_repo().get_by_id(kept["agent_id"])["deleted_at"] is None

    agents_repo().create(id="by-hand", owner_user_id="owner1", name="By Hand", slug="by-hand", status="ready")
    not_made_here = undo("by-hand")
    assert not_made_here.status_code == 409 and not_made_here.json()["detail"]["code"] == "creation_not_undoable"
    assert agents_repo().get_by_id("by-hand")["deleted_at"] is None


def test_a_message_landing_while_the_agent_is_deleted_is_refused(creation_world):
    from app.chat.agent_use import AgentUnavailable, using_agent
    from src.repositories import agent_settings_changes_repo, agents_repo, chat_message_repo

    made = _create(creation_world, _live_turn(creation_world), key="racing-helper").json()

    def land():
        chat_message_repo().append_message(
            session_id=made["conversation_id"], role="user", content="hello", sender_email=OWNER
        )

    with agent_settings_changes_repo().agent_use_fence(made["agent_id"], exclusive=True):
        with pytest.raises(AgentUnavailable) as deleting, using_agent(made["agent_id"]):
            land()
        agents_repo().soft_delete(made["agent_id"])
    with pytest.raises(AgentUnavailable) as deleted, using_agent(made["agent_id"]):
        land()
    assert deleting.value.code == "agent_deleting" and deleted.value.code == "agent_deleted"
    assert not any(m.role == "user" for m in chat_message_repo().list_recent_messages(made["conversation_id"]))


def test_undo_refuses_while_a_message_is_landing_on_the_agent(creation_world, monkeypatch):
    from app.api.broker import _mint_identity_jwt
    from app.chat.agent_use import using_agent
    from src.repositories import agent_settings_changes_pg, agents_repo

    monkeypatch.setattr(agent_settings_changes_pg, "USE_FENCE_TIMEOUT_MS", 100)
    made = _create(creation_world, _live_turn(creation_world), key="landing-helper").json()
    with using_agent(made["agent_id"]):
        refused = creation_world.client.post(
            f"{PATH}/{made['agent_id']}/undo-in-chat",
            headers=_auth(_mint_identity_jwt(_live_turn(creation_world).id)),
            json={},
        )
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "agent_in_use"
    assert agents_repo().get_by_id(made["agent_id"])["deleted_at"] is None


def test_a_greeting_leads_the_open_check_and_a_settled_agent_asks_nothing(creation_world):
    from src.repositories import agents_repo, chat_message_repo

    world = creation_world
    greeting = "I know my job: checking invoices."

    def opened(**changes):
        made = _create(world, _live_turn(world), **changes)
        assert made.status_code == 201, made.text
        body = made.json()
        messages = chat_message_repo().list_recent_messages(body["conversation_id"])
        return agents_repo().get_by_id(body["agent_id"]), [m.content for m in messages]

    settled, greeted = opened(
        key="settled",
        name="Settled",
        instructions="Check invoices.\n\nBefore acting, check with me: before any write, send or delete.",
        greeting=greeting,
    )
    assert settled["greeting"] == greeting and greeted == [greeting]

    _agent, asked = opened(key="check-open", name="Check Open", greeting=greeting)
    assert len(asked) == 1 and asked[0].startswith(greeting) and "check with you before acting" in asked[0]


@pytest.mark.parametrize("choice", ["writes", "outside", "deletes", "every_step"])
def test_check_before_settles_the_check_at_creation(creation_world, choice):
    from src.agent_chat_setup.check_before import check_before_line, check_before_of
    from src.repositories import agents_repo, chat_message_repo

    greeting = "Hi, I am your invoice helper."
    made = _create(
        creation_world,
        _live_turn(creation_world),
        key=f"check-{choice}",
        instructions="Check invoices.\n\nBefore acting, check with me: before every step: show me the plan first.",
        check_before=choice,
        greeting=greeting,
    )
    assert made.status_code == 201, made.text
    agent = agents_repo().get_by_id(made.json()["agent_id"])
    assert agent["system_prompt"] == f"Check invoices.\n\n{check_before_line(choice)}"
    assert check_before_of(agent["system_prompt"]) == choice
    messages = chat_message_repo().list_recent_messages(made.json()["conversation_id"])
    assert [m.content for m in messages] == [greeting]


def test_unknown_check_before_is_refused_and_absent_keeps_the_question(creation_world):
    from src.repositories import chat_message_repo

    refused = _create(creation_world, _live_turn(creation_world), key="check-bad", check_before="never")
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "invalid_check_before"

    asked = _create(creation_world, _live_turn(creation_world), key="check-absent", check_before="  ")
    assert asked.status_code == 201, asked.text
    messages = chat_message_repo().list_recent_messages(asked.json()["conversation_id"])
    assert len(messages) == 1 and "check with you before acting" in messages[0].content


def test_check_before_keeps_the_template_job(creation_world):
    from src.agent_chat_setup.check_before import check_before_line, with_check_before_removed
    from src.repositories import agents_repo

    made = _create(
        creation_world,
        _live_turn(creation_world),
        key="template-check",
        name="Sql Helper",
        instructions=None,
        template_entity_id="builtin:sql-helper",
        check_before="deletes",
    )
    assert made.status_code == 201, made.text
    prompt = agents_repo().get_by_id(made.json()["agent_id"])["system_prompt"]
    assert prompt.endswith(check_before_line("deletes"))
    assert with_check_before_removed(prompt).strip()
