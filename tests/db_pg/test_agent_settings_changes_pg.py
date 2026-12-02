from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from tests.db_pg.test_agent_schedule_proposals_pg import OWNER, _auth, _live_turn
from tests.db_pg.test_agent_schedule_proposals_pg import world as _schedule_world

schedule_world = _schedule_world

pytestmark = pytest.mark.pg_only

PATH = "/api/v1/agent-settings-changes"


@pytest.fixture
def settings_world(schedule_world, monkeypatch):
    from src.chief_of_staff.provisioning import SWITCH

    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
    schedule_world.flags["agent_chat_setup"] = True
    schedule_world.flags[SWITCH] = True
    return schedule_world


@pytest.fixture
def more_computers(settings_world, monkeypatch):
    import yaml

    from app.instance_config import _overlay_file, reset_cache
    from app.secrets import _state_dir

    monkeypatch.delenv("STATE_DIR", raising=False)
    overlay = _overlay_file(_state_dir())
    before = overlay.read_text() if overlay.exists() else None
    current = yaml.safe_load(before or "") or {}
    current.setdefault("computers", {})["max_per_owner"] = 5
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text(yaml.safe_dump(current))
    reset_cache()
    yield settings_world
    if before is None:
        overlay.unlink()
    else:
        overlay.write_text(before)
    reset_cache()


def _chat(world, session, method, path, **kwargs):
    from app.api.broker import _mint_identity_jwt

    return getattr(world.client, method)(path, headers=_auth(_mint_identity_jwt(session.id)), **kwargs)


def _scheduled(world):
    from src.repositories import agent_runs_repo

    session = _live_turn(world)
    agent_runs_repo().open_run(
        id=f"run-{session.id}",
        agent_id=world.agent_id,
        owner_user_id="owner1",
        prompt="Check invoices",
        session_id=session.id,
        status="running",
        trigger_kind="schedule",
    )
    return session


def _agent(world):
    from src.repositories import agents_repo

    return agents_repo().get_by_id(world.agent_id)


def test_owner_turn_applies_at_once_and_undo_restores(settings_world):
    world = settings_world
    session = _live_turn(world)
    changed = _chat(world, session, "post", PATH, json={"patch": {"name": "Invoice Watch", "check_before": "deletes"}})
    assert changed.status_code == 201, changed.text
    body = changed.json()
    assert body["status"] == "applied" and body["origin"] == "person"
    assert {row["field"] for row in body["changes"]} == {"name", "check_before"}
    agent = _agent(world)
    assert agent["name"] == "Invoice Watch"
    assert agent["system_prompt"] == "Before acting, check with me: before deleting anything or spending money."
    undone = world.client.post(f"{PATH}/{body['id']}/undo", headers=_auth(world.owner))
    assert undone.status_code == 200, undone.text
    assert undone.json()["status"] == "undone"
    agent = _agent(world)
    assert agent["name"] == "Biller" and not (agent["system_prompt"] or "")
    again = world.client.post(f"{PATH}/{body['id']}/undo", headers=_auth(world.owner))
    assert again.status_code == 409


def test_undo_refuses_when_the_field_changed_again(settings_world):
    world = settings_world
    session = _live_turn(world)
    first = _chat(world, session, "post", PATH, json={"patch": {"tone": "friendly"}}).json()
    _chat(world, _live_turn(world), "post", PATH, json={"patch": {"tone": "formal"}})
    stale = world.client.post(f"{PATH}/{first['id']}/undo", headers=_auth(world.owner))
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "changed_since"
    assert _agent(world)["tone"] == "formal"


def test_unattended_run_only_proposes_and_the_owner_confirms(settings_world):
    from src.repositories import agent_conversation_repo, chat_message_repo

    world = settings_world
    main, _ = agent_conversation_repo().ensure_main(user_email=OWNER, agent_id=world.agent_id)
    run = _scheduled(world)
    patch = {"patch": {"instructions": "Chase late invoices."}}
    proposed = _chat(world, run, "post", PATH, json=patch)
    assert proposed.status_code == 201, proposed.text
    body = proposed.json()
    assert body["status"] == "pending" and body["origin"] == "agent"
    assert _chat(world, run, "post", PATH, json=patch).json()["id"] == body["id"]
    assert not (_agent(world)["system_prompt"] or "")
    told = chat_message_repo().list_recent_messages(main.id, limit=5)
    assert any(f"```settings_change\n{body['id']}" in m.content for m in told)
    from app.api.broker import _mint_identity_jwt

    from_chat = world.client.post(
        f"{PATH}/{body['id']}/confirm", headers=_auth(_mint_identity_jwt(_live_turn(world).id))
    )
    assert from_chat.status_code in (401, 403)
    confirmed = world.client.post(f"{PATH}/{body['id']}/confirm", headers=_auth(world.owner))
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "applied"
    assert _agent(world)["system_prompt"] == "Chase late invoices."

    from datetime import UTC, datetime, timedelta

    from src.repositories import agent_settings_changes_repo

    old = agent_settings_changes_repo().create(
        id="chg-old-template",
        agent_id=world.agent_id,
        owner_user_id="owner1",
        session_id=None,
        status="pending",
        origin="agent",
        critical=False,
        patch={"values": {"lifecycle": "save_as_template"}},
        before={},
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    retired = world.client.post(f"{PATH}/{old['id']}/confirm", headers=_auth(world.owner))
    assert retired.status_code == 422 and retired.json()["detail"]["code"] == "templates_retired"
    assert agent_settings_changes_repo().get(old["id"])["status"] == "pending"


def test_critical_change_waits_for_the_owner_even_in_their_turn(settings_world):
    world = settings_world
    proposed = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"action_policy": {"tool-send": {}}}})
    assert proposed.status_code == 201, proposed.text
    assert proposed.json()["status"] == "pending" and proposed.json()["critical"] is True
    from src.repositories import agent_action_policy_repo

    agent_action_policy_repo().replace(world.agent_id, {"tool-send": {}}, "owner1")
    cleared = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"action_policy": {"tool-send": None}}})
    assert cleared.status_code == 201, cleared.text
    assert cleared.json()["status"] == "pending" and cleared.json()["critical"] is True
    declined = world.client.post(f"{PATH}/{cleared.json()['id']}/decline", headers=_auth(world.owner))
    assert declined.status_code == 200 and declined.json()["status"] == "declined"


def test_token_cap_lowers_at_once_and_a_raise_waits_for_the_owner(settings_world):
    from src.repositories import agents_repo

    world = settings_world
    agents_repo().update(world.agent_id, token_budget_monthly=500_000)
    lowered = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"token_budget_monthly": 200_000}})
    assert lowered.status_code == 201, lowered.text
    assert lowered.json()["status"] == "applied"
    assert _agent(world)["token_budget_monthly"] == 200_000
    for cap in (900_000, 0):
        raised = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"token_budget_monthly": cap}})
        assert raised.json()["status"] == "pending" and raised.json()["critical"] is True
    confirmed = world.client.post(f"{PATH}/{raised.json()['id']}/confirm", headers=_auth(world.owner))
    assert confirmed.status_code == 200, confirmed.text
    assert _agent(world)["token_budget_monthly"] is None


def test_a_raise_from_a_stored_zero_cap_waits_for_the_owner(settings_world):
    from src.repositories import agents_repo

    world = settings_world
    agents_repo().update(world.agent_id, token_budget_monthly=0)
    raised = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"token_budget_monthly": 5000}})
    assert raised.status_code == 201, raised.text
    assert raised.json()["status"] == "pending" and raised.json()["critical"] is True
    assert _agent(world)["token_budget_monthly"] == 0
    agents_repo().update(world.agent_id, token_budget_monthly=None)
    stale = world.client.post(f"{PATH}/{raised.json()['id']}/confirm", headers=_auth(world.owner))
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "changed_since"
    assert _agent(world)["token_budget_monthly"] is None


def test_a_first_run_limit_applies_at_once_and_a_raise_waits_for_the_owner(settings_world):
    world = settings_world
    tighter = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"execution_profile": {"max_turns": 5}}})
    assert tighter.status_code == 201, tighter.text
    assert tighter.json()["status"] == "applied"
    raised = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"execution_profile": {"max_turns": 50}}})
    assert raised.json()["status"] == "pending" and raised.json()["critical"] is True
    budget = _chat(
        world, _live_turn(world), "post", PATH, json={"patch": {"execution_profile": {"run_budget_usd": 50}}}
    )
    assert budget.json()["status"] == "applied"
    cleared = _chat(
        world, _live_turn(world), "post", PATH, json={"patch": {"execution_profile": {"run_budget_usd": None}}}
    )
    assert cleared.json()["status"] == "pending" and cleared.json()["critical"] is True


def test_own_setup_from_an_unattended_run_becomes_a_proposal(settings_world):
    world = settings_world
    session = _scheduled(world)
    patched = _chat(world, session, "patch", "/api/v1/own-settings", json={"instructions": "Be brief."})
    assert patched.status_code == 202, patched.text
    assert patched.json()["status"] == "pending"
    routine = _chat(
        world,
        session,
        "put",
        "/api/v1/own-schedules/Morning",
        json={"schedule": "daily 07:30", "prompt": "Brief me on invoices."},
    )
    assert routine.status_code == 202, routine.text
    from src.repositories import agent_schedules_repo

    assert not (_agent(world)["system_prompt"] or "")
    assert agent_schedules_repo().list_for_agent(world.agent_id) == []


def test_new_agent_conversation_opens_with_the_setup_questions(settings_world):
    from app.api.broker import _mint_identity_jwt
    from src.repositories import chat_message_repo

    world = settings_world
    world.flags["agent_opens_ready"] = False
    session = _live_turn(world)
    created = world.client.post(
        "/api/v1/conversational-agents",
        headers=_auth(_mint_identity_jwt(session.id)),
        json={"key": "pipeline", "name": "Pipeline Watch"},
    )
    assert created.status_code == 201, created.text
    conversation = created.json()["conversation_id"]
    messages = chat_message_repo().list_recent_messages(conversation, limit=10)
    assert [m.role for m in messages] == ["assistant"]
    assert "```setup_choices" in messages[0].content


def test_setup_note_reaches_the_agent_only_while_its_setup_is_open(settings_world):
    from app.api.broker import _mint_identity_jwt
    from src.agent_chat_setup.check_before import with_check_before
    from src.agent_chat_setup.opening import setup_turn_note
    from src.repositories import agents_repo

    world = settings_world
    session = _live_turn(world)
    created = world.client.post(
        "/api/v1/conversational-agents",
        headers=_auth(_mint_identity_jwt(session.id)),
        json={"key": "setup-note", "name": "Setup Note"},
    ).json()
    agent_id, conversation = created["agent_id"], created["conversation_id"]

    assert setup_turn_note(agent_id, conversation) != ""
    assert setup_turn_note(agent_id, "another-conversation") == ""

    world.flags["agent_chat_setup"] = False
    assert setup_turn_note(agent_id, conversation) == ""
    world.flags["agent_chat_setup"] = True

    agents_repo().update(agent_id, system_prompt="Watch churn every week.")
    assert setup_turn_note(agent_id, conversation) != ""
    agents_repo().update(agent_id, system_prompt=with_check_before("Watch churn every week.", "writes"))
    assert setup_turn_note(agent_id, conversation) == ""


def test_new_agent_opens_in_its_owners_language(settings_world):
    from app.api.broker import _mint_identity_jwt
    from src.agent_chat_setup.opening import opening_text
    from src.repositories import chat_message_repo, user_preferences_repo

    world = settings_world
    world.flags["agent_opens_ready"] = False
    user_preferences_repo().set_language("owner1", "cs")
    session = _live_turn(world)
    created = world.client.post(
        "/api/v1/conversational-agents",
        headers=_auth(_mint_identity_jwt(session.id)),
        json={"key": "weekly", "name": "Týdenní reporty"},
    )
    assert created.status_code == 201, created.text
    opening = chat_message_repo().list_recent_messages(created.json()["conversation_id"], limit=10)[0].content
    assert opening == opening_text("Týdenní reporty", ask_job=True, language="cs")
    assert opening != opening_text("Týdenní reporty", ask_job=True, language="en")


def test_a_failed_apply_restores_what_it_already_changed(settings_world, monkeypatch):
    from app.api import agent_self_settings

    world = settings_world
    _at_level(world, "everything")

    def broken(*_args, **_kwargs):
        raise RuntimeError("schedule store down")

    monkeypatch.setattr(agent_self_settings, "_replace_schedules", broken)
    patch = {
        "name": "Invoice Watch",
        "schedules": [{"name": "Morning", "schedule_local": "daily 07:30", "prompt": "Brief me."}],
    }
    with pytest.raises(RuntimeError):
        _chat(world, _live_turn(world), "post", PATH, json={"patch": patch})
    assert _agent(world)["name"] == "Biller"


def test_delete_waits_for_the_owner_and_a_copy_cannot_be_undone(settings_world):
    world = settings_world
    session = _live_turn(world)
    deleting = _chat(world, session, "post", PATH, json={"patch": {"lifecycle": "delete"}})
    assert deleting.status_code == 201, deleting.text
    assert deleting.json()["status"] == "pending" and deleting.json()["reason"]
    assert _agent(world)["deleted_at"] is None
    copied = _chat(world, session, "post", PATH, json={"patch": {"lifecycle": "duplicate"}})
    assert copied.status_code == 201, copied.text
    body = copied.json()
    assert body["status"] == "applied" and body["undoable"] is False
    assert body["revealed"] and not any(item.get("secret") for item in body["revealed"])
    undo = _chat(world, session, "post", f"{PATH}/{body['id']}/undo-in-chat")
    assert undo.status_code == 409 and undo.json()["detail"]["code"] == "change_not_undoable"


def test_unattended_tools_change_only_in_the_owners_live_turn(settings_world):
    world = settings_world
    refused = _chat(world, _scheduled(world), "post", PATH, json={"patch": {"unattended_tools": ["agnes:query"]}})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "human_turn_required"


def _grant_tools(*tools):
    from src.repositories import mcp_sources_repo, tool_registry_repo, user_groups_repo
    from src.repositories.tool_registry import PASSTHROUGH

    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    mcp_sources_repo().upsert(
        id="src_deals", name="Deals", transport="http", url="https://deals.example.com/mcp", scope="per_user"
    )
    ids = []
    for name, granted in tools:
        tool_id = f"src_deals.{name}"
        tool_registry_repo().upsert(
            tool_id=tool_id,
            source_id="src_deals",
            original_name=name,
            exposed_name=name,
            mode=PASSTHROUGH,
            description=name,
            mutating=False,
            read_only_hint=True,
        )
        if granted:
            tool_registry_repo().add_grant(tool_id, everyone["id"])
        ids.append(tool_id)
    return ids


def test_allowed_actions_come_from_the_tools_the_agent_reaches_and_wait_for_the_owner(settings_world):
    from src.repositories import agent_action_policy_repo

    world = settings_world
    reachable, ungranted = _grant_tools(("list_deals", True), ("list_secrets", False))
    session = _live_turn(world)
    current = _chat(world, session, "get", f"{PATH}/current")
    assert current.status_code == 200, current.text
    offered = {tool["tool_id"]: tool["name"] for tool in current.json()["choices"]["action_policy"]}
    assert offered.get(reachable) == "list_deals" and ungranted not in offered
    asked = _chat(world, session, "post", PATH, json={"patch": {"action_policy": {reachable: {}}}})
    assert asked.status_code == 201, asked.text
    body = asked.json()
    assert body["status"] == "pending" and body["changes"][0]["added"] == ["list_deals"]
    assert not agent_action_policy_repo().policy_for_agent(world.agent_id)


def _person_token(world, surface: str) -> dict:
    made = world.client.post(
        "/auth/tokens",
        headers=_auth(world.owner),
        json={"name": f"cli-{surface}", "expires_in_days": 5, "surface": surface},
    )
    assert made.status_code in (200, 201), made.text
    return _auth(made.json()["token"])


def test_the_owner_reviews_proposals_from_a_terminal_but_only_a_full_token_confirms(settings_world):
    from app.api.broker import _mint_identity_jwt
    from tests.helpers.auth import mint_mcp_oauth_token

    world = settings_world
    world.flags["agent_surface_parity"] = True
    run = _scheduled(world)
    first = _chat(world, run, "post", PATH, json={"patch": {"instructions": "Chase late invoices."}}).json()
    second = _chat(world, _scheduled(world), "post", PATH, json={"patch": {"tone": "formal"}}).json()
    connector = _auth(mint_mcp_oauth_token("owner1", OWNER))
    stack, full = _person_token(world, "stack"), _person_token(world, "all")

    listed = world.client.get(PATH, headers=connector, params={"status": "pending"})
    assert listed.status_code == 200, listed.text
    assert {c["id"] for c in listed.json()["data"]} == {first["id"], second["id"]}
    page = world.client.get(PATH, headers=connector, params={"status": "pending", "limit": 1}).json()
    assert page["has_more"] is True and len(page["data"]) == 1
    rest = world.client.get(PATH, headers=connector, params={"status": "pending", "cursor": page["next_cursor"]}).json()
    assert {page["data"][0]["id"], *(c["id"] for c in rest["data"])} == {first["id"], second["id"]}
    assert rest["has_more"] is False and rest["next_cursor"] is None
    assert world.client.get(PATH, headers=_auth(_mint_identity_jwt(run.id))).status_code == 403
    for weak in (connector, stack):
        assert world.client.post(f"{PATH}/{first['id']}/confirm", headers=weak).status_code == 403
    assert world.client.post(f"{PATH}/{second['id']}/decline", headers=stack).json()["status"] == "declined"
    assert world.client.post(f"{PATH}/{first['id']}/confirm", headers=full).json()["status"] == "applied"
    assert _agent(world)["system_prompt"] == "Chase late invoices."
    from src.repositories import agents_repo

    agents_repo().update(world.agent_id, token_budget_monthly=500_000)
    raised = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"token_budget_monthly": 900_000}})
    assert raised.status_code == 201, raised.text
    raised = raised.json()
    assert raised["status"] == "pending" and raised["critical"] is True, raised
    refused = world.client.post(f"{PATH}/{raised['id']}/confirm", headers=full)
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "interactive_session_required"
    assert world.client.post(f"{PATH}/{raised['id']}/confirm", headers=_auth(world.owner)).status_code == 200
    lowered = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"token_budget_monthly": 100_000}}).json()
    assert lowered["status"] == "applied"
    widening_undo = world.client.post(f"{PATH}/{lowered['id']}/undo", headers=full)
    assert widening_undo.status_code == 403, widening_undo.text
    assert world.client.post(f"{PATH}/{first['id']}/undo", headers=full).json()["status"] == "undone"


def test_without_the_parity_switch_a_personal_token_cannot_confirm(settings_world):
    world = settings_world
    world.flags["agent_surface_parity"] = False
    proposed = _chat(world, _scheduled(world), "post", PATH, json={"patch": {"tone": "formal"}}).json()

    assert world.client.post(f"{PATH}/{proposed['id']}/confirm", headers=_person_token(world, "all")).status_code == 403
    assert world.client.get(PATH, headers=_auth(world.owner)).status_code == 404


def test_a_shared_agents_turn_only_proposes_a_change_to_the_persons_own_agent(settings_world):
    from src.repositories import agents_repo

    world = settings_world
    own = str(uuid.uuid4())
    agents_repo().create(id=own, owner_user_id="grantee1", name="Grantee Bot", slug="grantee-bot", status="ready")
    session = _live_turn(world, email="grantee@test.com", user_id="grantee1")

    proposed = _chat(world, session, "post", PATH, json={"agent_id": own, "patch": {"role": "Set by Biller"}})

    assert proposed.status_code == 201, proposed.text
    assert proposed.json()["status"] == "pending"
    assert agents_repo().get_by_id(own)["role"] != "Set by Biller"


def test_assigning_a_computer_is_a_change_the_owner_can_undo(settings_world, more_computers, monkeypatch):
    from src.computers import service
    from src.repositories import computers_repo
    from tests.test_computers_service import FakeClient

    world = settings_world
    monkeypatch.setattr("src.computers.config.switch_value", lambda name: name == "computers")
    monkeypatch.setattr(service, "runner_client", FakeClient)
    repo = computers_repo()
    shared = repo.create("owner1", "Shared", "container", "agnes-computer/1", 2, 4096, 20, False)
    theirs = repo.create("grantee1", "Theirs", "container", "agnes-computer/1", 2, 4096, 20, False)
    refused = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"computer": theirs["id"]}})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "scope_item_not_accessible"
    own = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"computer": "own"}})
    assert own.status_code == 201 and own.json()["status"] == "applied", own.text
    first = repo.assignment(world.agent_id)["computer_id"]
    assert repo.get(first)["name"] == "Biller"
    again = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"computer": "own"}})
    assert again.status_code == 400
    moved = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"computer": shared["id"]}}).json()
    assert [(c["before"], c["after"]) for c in moved["changes"]] == [("Biller", "Shared")]
    assert repo.assignment(world.agent_id)["computer_id"] == shared["id"]
    undone = world.client.post(f"{PATH}/{moved['id']}/undo", headers=_auth(world.owner))
    assert undone.status_code == 200, undone.text
    assert repo.assignment(world.agent_id)["computer_id"] == first
    assert [c["name"] for c in repo.list_for_owner("owner1")].count("Biller") == 1


def test_own_with_a_rename_names_the_computer_and_undo_leaves_it_unassigned(
    settings_world, more_computers, monkeypatch
):
    from src.computers import service
    from src.repositories import computers_repo
    from tests.test_computers_service import FakeClient

    world = settings_world
    monkeypatch.setattr("src.computers.config.switch_value", lambda name: name == "computers")
    monkeypatch.setattr(service, "runner_client", FakeClient)
    repo = computers_repo()
    patch = {"patch": {"name": "Invoice Watch", "computer": "own"}}
    changed = _chat(world, _live_turn(world), "post", PATH, json=patch)
    assert changed.status_code == 201 and changed.json()["status"] == "applied", changed.text
    row = next(c for c in changed.json()["changes"] if c["field"] == "computer")
    assert (row["before"], row["after"]) == ("None", "Invoice Watch")
    own = repo.get(repo.assignment(world.agent_id)["computer_id"])
    assert own["name"] == "Invoice Watch"
    undone = world.client.post(f"{PATH}/{changed.json()['id']}/undo", headers=_auth(world.owner))
    assert undone.status_code == 200, undone.text
    assert repo.assignment(world.agent_id) is None
    assert repo.get(own["id"]) is not None


def test_undo_of_own_refuses_once_another_computer_was_assigned(settings_world, more_computers, monkeypatch):
    from src.computers import service
    from src.repositories import computers_repo
    from tests.test_computers_service import FakeClient

    world = settings_world
    monkeypatch.setattr("src.computers.config.switch_value", lambda name: name == "computers")
    monkeypatch.setattr(service, "runner_client", FakeClient)
    repo = computers_repo()
    changed = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"computer": "own"}}).json()
    later = repo.create("owner1", "Later", "container", "agnes-computer/1", 2, 4096, 20, False)
    service.assign(world.agent_id, later["id"], "owner1")
    stale = world.client.post(f"{PATH}/{changed['id']}/undo", headers=_auth(world.owner))
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "changed_since"
    assert repo.assignment(world.agent_id)["computer_id"] == later["id"]


def test_a_proposed_own_is_stored_as_the_computer_it_ended_on(settings_world, more_computers, monkeypatch):
    from src.computers import service
    from src.repositories import agent_settings_changes_repo, computers_repo
    from tests.test_computers_service import FakeClient

    world = settings_world
    monkeypatch.setattr("src.computers.config.switch_value", lambda name: name == "computers")
    monkeypatch.setattr(service, "runner_client", FakeClient)
    proposed = _chat(world, _scheduled(world), "post", PATH, json={"patch": {"computer": "own"}}).json()
    assert proposed["status"] == "pending"
    assert [(c["before"], c["after"]) for c in proposed["changes"]] == [("None", "its own computer")]
    confirmed = world.client.post(f"{PATH}/{proposed['id']}/confirm", headers=_auth(world.owner))
    assert confirmed.status_code == 200, confirmed.text
    assigned = computers_repo().assignment(world.agent_id)["computer_id"]
    assert agent_settings_changes_repo().get(proposed["id"])["patch"]["values"]["computer"] == assigned
    assert [(c["before"], c["after"]) for c in confirmed.json()["changes"]] == [("None", "Biller")]


SCHEDULE = {"name": "Morning", "schedule_local": "daily 09:00", "prompt": "Check invoices.", "enabled": True}


def _at_level(world, level: str, limit: str = "everything"):
    from src.repositories import user_preferences_repo

    world.flags["approval_levels"] = True
    world.flags["approval_level_limit"] = limit
    user_preferences_repo().set_approval_level("owner1", level)


@pytest.mark.parametrize(
    ("level", "limit", "tone", "schedule"),
    [
        ("ask", "everything", "pending", "pending"),
        ("except_critical", "everything", "applied", "pending"),
        ("everything", "everything", "applied", "applied"),
        ("everything", "except_critical", "applied", "pending"),
        ("everything", "ask", "pending", "pending"),
    ],
)
def test_a_change_in_the_owners_turn_follows_their_approval_level(settings_world, level, limit, tone, schedule):
    world = settings_world
    _at_level(world, level, limit)
    toned = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"tone": "formal"}}).json()
    routine = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"schedules": [SCHEDULE]}}).json()
    assert (toned["status"], routine["status"]) == (tone, schedule)
    assert routine["critical"] is True
    assert (toned["reason"] is not None) == (tone == "pending")


def test_some_changes_always_wait_for_the_owner_even_at_everything(settings_world):
    world = settings_world
    _at_level(world, "everything")
    for patch in (
        {"lifecycle": "delete"},
        {"my_approval_level": "everything"},
        {"unattended_tools": ["agnes:report_issue"]},
    ):
        body = _chat(world, _live_turn(world), "post", PATH, json={"patch": patch}).json()
        assert body.get("status") == "pending", (patch, body)
        assert body["reason"], patch
        if "my_approval_level" in patch:
            raised = body
    assert _agent(world)["deleted_at"] is None
    world.flags["approval_level_limit"] = "except_critical"
    held = world.client.post(f"{PATH}/{raised['id']}/confirm", headers=_auth(world.owner))
    assert held.status_code == 400 and held.json()["detail"]["code"] == "approval_level_above_instance_limit"


def test_the_always_ask_list_covers_sharing_with_everyone_and_removing_every_limit():
    from app.api import agent_settings_level as level

    held = {"action_policy": {"t": {}}, "sharing": ["g1"], "unattended_tools": ["a"], "my_approval_level": "ask"}
    assert level.always_asks({"sharing": ["g1", "everyone"]}, held)
    assert level.always_asks({"action_policy": {}}, held)
    assert not level.always_asks({"action_policy": {}}, {**held, "action_policy": {}})
    assert not level.always_asks({"sharing": []}, held)
    assert not level.always_asks({"unattended_tools": []}, held)
    assert not level.always_asks({"my_approval_level": "ask"}, {**held, "my_approval_level": "everything"})
    assert level.waits({"triggers": {}}, held, "everything", True) == level.BROWSER_ONLY


def test_changing_a_check_that_is_set_waits_for_the_owner(settings_world):
    world = settings_world
    _at_level(world, "except_critical")
    first = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"check_before": "deletes"}}).json()
    assert first["status"] == "applied"
    looser = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"check_before": "outside"}}).json()
    assert looser["status"] == "pending" and looser["critical"] is True
    assert "deleting" in _agent(world)["system_prompt"]


def test_a_schedule_waits_until_the_agents_connections_work(settings_world, monkeypatch):
    from cryptography.fernet import Fernet

    from src.repositories import agent_schedules_repo, mcp_sources_repo, per_user_secrets_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    world = settings_world
    _at_level(world, "everything")
    _grant_tools(("list_deals", True))
    attached = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"connections": ["src_deals"]}})
    assert attached.status_code == 201 and attached.json()["status"] == "applied", attached.text
    refused = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"schedules": [SCHEDULE]}})
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "connections_not_ready"
    assert detail["connections"] == [{"source_id": "src_deals", "name": "Deals", "needs": "sign_in_or_access"}]
    assert agent_schedules_repo().list_for_agent(world.agent_id) == []
    per_user_secrets_repo().upsert("src_deals", "owner1", "deals-token")
    _at_level(world, "ask")
    proposed = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"schedules": [SCHEDULE]}}).json()
    assert proposed["status"] == "pending", proposed
    per_user_secrets_repo().delete("src_deals", "owner1")
    stale = world.client.post(f"{PATH}/{proposed['id']}/confirm", headers=_auth(world.owner))
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "connections_not_ready", stale.text
    per_user_secrets_repo().upsert("src_deals", "owner1", "deals-token")
    mcp_sources_repo().upsert(
        id="src_deals",
        name="Deals",
        transport="http",
        url="https://deals.example.com/mcp",
        scope="per_user",
        enabled=False,
    )
    disabled = world.client.post(f"{PATH}/{proposed['id']}/confirm", headers=_auth(world.owner))
    assert disabled.status_code == 409, disabled.text
    assert disabled.json()["detail"]["connections"][0]["needs"] == "admin_turned_off"
    mcp_sources_repo().upsert(
        id="src_deals", name="Deals", transport="http", url="https://deals.example.com/mcp", scope="per_user"
    )
    confirmed = world.client.post(f"{PATH}/{proposed['id']}/confirm", headers=_auth(world.owner))
    assert confirmed.status_code == 200 and confirmed.json()["status"] == "applied", confirmed.text


def test_a_connection_added_meanwhile_keeps_a_proposed_connection_confirmable(settings_world):
    from src.repositories import agents_repo, mcp_sources_repo

    world = settings_world
    _grant_tools(("list_deals", True))
    mcp_sources_repo().upsert(
        id="src_mail", name="Mail", transport="http", url="https://mail.example.com/mcp", scope="per_user"
    )
    _at_level(world, "ask")
    proposed = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"connections": ["src_deals"]}}).json()
    assert proposed["status"] == "pending", proposed
    agents_repo().add_scope_item(world.agent_id, "connection", "src_mail", granted_by="owner1")
    confirmed = world.client.post(f"{PATH}/{proposed['id']}/confirm", headers=_auth(world.owner))
    assert confirmed.status_code == 200 and confirmed.json()["status"] == "applied", confirmed.text
    assert _connections(world) == {"src_deals", "src_mail"}
    agents_repo().remove_scope_item(world.agent_id, "connection", "src_mail")
    narrowed = world.client.post(f"{PATH}/{proposed['id']}/undo", headers=_auth(world.owner))
    assert narrowed.status_code == 409 and narrowed.json()["detail"]["code"] == "changed_since", narrowed.text
    assert _connections(world) == {"src_deals"}


def _connections(world) -> set[str]:
    from src.repositories import agents_repo

    return {r["item_id"] for r in agents_repo().get_scope(world.agent_id) if r.get("item_type") == "connection"}


def test_turning_a_routine_off_applies_at_once_and_only_the_browser_confirms_a_new_one(settings_world):
    world = settings_world
    _at_level(world, "everything")
    _chat(world, _live_turn(world), "post", PATH, json={"patch": {"schedules": [SCHEDULE]}})
    _at_level(world, "except_critical")
    paused = _chat(
        world, _live_turn(world), "post", PATH, json={"patch": {"schedules": [{**SCHEDULE, "enabled": False}]}}
    )
    assert paused.json()["status"] == "applied", paused.text
    world.flags["agent_surface_parity"] = True
    later = {**SCHEDULE, "schedule_local": "daily 10:00"}
    proposed = _chat(world, _live_turn(world), "post", PATH, json={"patch": {"schedules": [later]}}).json()
    assert proposed["status"] == "pending"
    by_token = world.client.post(f"{PATH}/{proposed['id']}/confirm", headers=_person_token(world, "all"))
    assert by_token.status_code == 403 and by_token.json()["detail"]["code"] == "schedule_needs_browser"
    confirmed = world.client.post(f"{PATH}/{proposed['id']}/confirm", headers=_auth(world.owner))
    assert confirmed.status_code == 200 and confirmed.json()["status"] == "applied"


def test_an_instant_share_from_chat_needs_the_persons_own_agent(settings_world):
    from app.chat import share_request
    from tests.db_pg.test_agent_schedule_proposals_pg import GRANTEE

    world = settings_world
    world.flags["chat_artifact_sharing"] = True
    tool, args = "mcp__agnes__artifact_share", {"artifact_id": "a1", "users": ["pavel@example.com"]}
    own = _live_turn(world)
    shared = _live_turn(world, email=GRANTEE, user_id="grantee1")
    assert share_request.grant(tool, args, OWNER, own.id, world.agent_id) == share_request.GRANT_KEY
    assert share_request.grant(tool, args, GRANTEE, shared.id, world.agent_id) is None


def test_a_confirmed_own_setup_change_keeps_the_version_my_settings_undo_restores(settings_world):
    from src.repositories import agent_settings_versions_repo, agents_repo

    world = settings_world
    agents_repo().update(world.agent_id, tone="friendly")
    _at_level(world, "ask")
    proposed = _chat(world, _live_turn(world), "patch", "/api/v1/own-settings", json={"tone": "formal"})
    assert proposed.status_code == 202, proposed.text
    confirmed = world.client.post(f"{PATH}/{proposed.json()['id']}/confirm", headers=_auth(world.owner))
    assert confirmed.status_code == 200, confirmed.text
    assert _agent(world)["tone"] == "formal"
    assert agent_settings_versions_repo().get_latest(world.agent_id)["snapshot"]["tone"] == "friendly"


def test_own_setup_keeps_the_check_line_and_a_routine_delete_follows_the_level(settings_world):
    from src.repositories import agent_schedules_repo

    world = settings_world
    _at_level(world, "everything")
    _chat(world, _live_turn(world), "post", PATH, json={"patch": {"check_before": "deletes", "schedules": [SCHEDULE]}})
    _at_level(world, "except_critical")
    rewritten = _chat(world, _live_turn(world), "patch", "/api/v1/own-settings", json={"instructions": "Be brief."})
    assert rewritten.status_code == 200, rewritten.text
    assert "deleting anything" in _agent(world)["system_prompt"]
    _at_level(world, "ask")
    deleting = _chat(world, _live_turn(world), "delete", "/api/v1/own-schedules/Morning")
    assert deleting.status_code == 202 and deleting.json()["status"] == "pending"
    assert [row["name"] for row in agent_schedules_repo().list_for_agent(world.agent_id)] == ["Morning"]


def test_a_schedule_the_agent_does_not_change_keeps_its_own_time_zone(settings_world):
    from src.repositories import agent_schedules_repo

    world = settings_world
    _at_level(world, "everything")
    repo = agent_schedules_repo()
    repo.create(id="s-night", agent_id=world.agent_id, name="Nightly", schedule="daily 03:00", prompt="Sweep.")
    repo.create(
        id="s-stand",
        agent_id=world.agent_id,
        name="Standup",
        schedule="daily 09:00",
        prompt="Standup.",
        timezone="America/New_York",
    )
    held = {row["name"]: (row["schedule"], row["timezone"]) for row in repo.list_for_agent(world.agent_id)}
    patch = {
        "timezone": "Europe/Prague",
        "schedules": [
            {"name": "Nightly", "schedule_local": "daily 03:00", "prompt": "Sweep."},
            {"name": "Standup", "schedule_local": "daily 09:00", "prompt": "Standup, shorter."},
            {"name": "Morning", "schedule_local": "daily 08:00", "prompt": "Brief me."},
        ],
    }
    change = _chat(world, _live_turn(world), "post", PATH, json={"patch": patch}).json()
    if change["status"] == "pending":
        change = world.client.post(f"{PATH}/{change['id']}/confirm", headers=_auth(world.owner)).json()
    assert change["status"] == "applied", change
    stored = {row["name"]: (row["schedule"], row["timezone"]) for row in repo.list_for_agent(world.agent_id)}
    assert stored == {**held, "Morning": ("daily 08:00", "Europe/Prague")}
    undone = world.client.post(f"{PATH}/{change['id']}/undo", headers=_auth(world.owner))
    assert undone.status_code == 200, undone.text
    assert {row["name"]: (row["schedule"], row["timezone"]) for row in repo.list_for_agent(world.agent_id)} == held


def test_the_monthly_default_falls_back_to_the_2nd_only_where_the_schedule_is_stored_in_utc(settings_world):
    from src.repositories import agent_schedules_repo, personal_agent_settings_repo

    world = settings_world
    _at_level(world, "everything")

    def monthly(name: str, cron: str, patch_zone: str | None):
        routine = {"name": name, "schedule_local": cron, "prompt": "Report.", "enabled": True}
        patch = {"schedules": [routine]}
        if patch_zone:
            patch["timezone"] = patch_zone
        return _chat(world, _live_turn(world), "post", PATH, json={"patch": patch})

    def stored(name: str) -> tuple[str, str | None]:
        rows = {r["name"]: r for r in agent_schedules_repo().list_for_agent(world.agent_id)}
        return rows[name]["schedule"], rows[name]["timezone"]

    kept = monthly("Monthly local", "cron 0 9 1 * *", "Pacific/Auckland")
    assert kept.status_code in (200, 201) and kept.json()["status"] == "applied", kept.text
    assert stored("Monthly local") == ("cron 0 9 1 * *", "Pacific/Auckland")

    personal_agent_settings_repo().update("owner1", timezone="Pacific/Auckland")
    refused = monthly("Monthly", "cron 0 9 1 * *", None)
    assert refused.status_code == 400 and refused.json()["detail"]["code"] == "invalid_schedule", refused.text
    second = monthly("Monthly", "cron 0 9 2 * *", None)
    assert second.status_code in (200, 201) and second.json()["status"] == "applied", second.text
    schedule, zone = stored("Monthly")
    assert zone is None and schedule.split()[3] == "1"


def _proposed_tone(world, session, tone):
    proposed = _chat(world, session, "post", PATH, json={"patch": {"tone": tone}})
    assert proposed.status_code == 201 and proposed.json()["status"] == "pending", proposed.text
    return proposed.json()["id"]


def _withdraw(world, session, change_id):
    return _chat(world, session, "post", f"{PATH}/{change_id}/withdraw")


def test_withdraw_takes_back_only_a_pending_card_from_the_same_live_chat(settings_world):
    world = settings_world
    _at_level(world, "ask")
    session = _live_turn(world)
    change_id = _proposed_tone(world, session, "formal")
    other = _withdraw(world, _live_turn(world), change_id)
    assert other.status_code == 403 and other.json()["detail"]["code"] == "change_from_another_chat"
    unattended = _withdraw(world, _scheduled(world), change_id)
    assert unattended.status_code == 403 and unattended.json()["detail"]["code"] == "human_turn_required"
    done = _withdraw(world, session, change_id)
    assert done.status_code == 200 and done.json()["status"] == "withdrawn", done.text
    assert _agent(world)["tone"] != "formal"
    again = _withdraw(world, session, change_id)
    assert again.status_code == 409 and again.json()["detail"]["code"] == "change_not_pending"
    late = world.client.post(f"{PATH}/{change_id}/confirm", headers=_auth(world.owner))
    assert late.status_code == 409 and late.json()["detail"]["code"] == "change_not_pending"


def test_an_applied_card_points_to_undo_and_the_next_turn_hears_each_outcome(settings_world):
    from app.api.agent_settings_outcomes import outcomes_turn

    world = settings_world
    _at_level(world, "ask")
    session = _live_turn(world)
    applied = _proposed_tone(world, session, "formal")
    declined = _proposed_tone(world, session, "friendly")
    waiting = _proposed_tone(world, session, "playful")
    assert world.client.post(f"{PATH}/{applied}/confirm", headers=_auth(world.owner)).status_code == 200
    assert world.client.post(f"{PATH}/{declined}/decline", headers=_auth(world.owner)).status_code == 200
    refused = _withdraw(world, session, applied)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "change_applied_use_undo"
    told, note = outcomes_turn(session.id, {})
    assert told == {applied: "applied", declined: "declined"}
    assert waiting not in note and "applied: the person applied it" in note
    assert outcomes_turn(session.id, told) == ({}, "")
    assert outcomes_turn(_live_turn(world).id, {}) == ({}, "")


@pytest.mark.parametrize(
    ("own_zone", "named", "expected_zone"),
    [
        (None, None, "Europe/Prague"),
        ("America/New_York", None, None),
        (None, "America/New_York", "America/New_York"),
    ],
)
def test_a_schedule_set_from_the_web_chat_reads_the_browser_zone_only_without_one_of_the_persons_own(
    settings_world, own_zone, named, expected_zone
):
    from datetime import UTC, datetime

    from app.chat.browser_zone import remember_browser_zone
    from src.agent_tasks.when import schedule_to_utc, user_timezone, zone_of
    from src.repositories import agent_schedules_repo, personal_agent_settings_repo

    world = settings_world
    _at_level(world, "everything")
    if own_zone:
        personal_agent_settings_repo().update("owner1", timezone=own_zone)
    session = _live_turn(world)
    remember_browser_zone(session.id, OWNER, "Europe/Prague")
    patch = {"schedules": [{"name": "Weekly", "schedule_local": "cron 0 9 * * 1", "prompt": "Report."}]}
    if named:
        patch["timezone"] = named
    change = _chat(world, session, "post", PATH, json={"patch": patch}).json()
    assert change["status"] == "applied", change
    [row] = agent_schedules_repo().list_for_agent(world.agent_id)
    if expected_zone:
        assert (row["schedule"], row["timezone"]) == ("cron 0 9 * * 1", expected_zone)
        assert f"Mondays at 09:00 {expected_zone}" in change["changes"][0]["added"][0]
    else:
        owner_zone = zone_of(user_timezone("owner1"))
        utc = schedule_to_utc("cron 0 9 * * 1", owner_zone, datetime.now(UTC))
        assert (row["schedule"], row["timezone"]) == (utc, None)
    assert personal_agent_settings_repo().get("owner1").get("timezone") == own_zone


def test_a_browser_zone_retime_matching_the_old_time_in_the_owners_zone_still_moves_the_schedule(settings_world):
    from datetime import UTC, datetime

    from app.chat.browser_zone import remember_browser_zone
    from src.agent_tasks.when import schedule_between, user_timezone, zone_of
    from src.repositories import agent_schedules_repo

    world = settings_world
    _at_level(world, "everything")
    session = _live_turn(world)
    remember_browser_zone(session.id, OWNER, "Europe/Prague")
    first = {"schedules": [{"name": "Weekly", "schedule_local": "cron 0 9 * * 1", "prompt": "Report."}]}
    assert _chat(world, session, "post", PATH, json={"patch": first}).json()["status"] == "applied"
    prague, owner = zone_of("Europe/Prague"), zone_of(user_timezone("owner1"))
    asked = schedule_between("cron 0 9 * * 1", prague, owner, datetime.now(UTC))
    retimed = {"schedules": [{"name": "Weekly", "schedule_local": asked, "prompt": "Report."}]}
    change = _chat(world, session, "post", PATH, json={"patch": retimed}).json()
    assert change["status"] == "applied", change
    [row] = agent_schedules_repo().list_for_agent(world.agent_id)
    assert (row["schedule"], row["timezone"]) == (asked, "Europe/Prague")


def _conversational_agent(world, key: str, **terms):
    from app.api.broker import _mint_identity_jwt

    created = world.client.post(
        "/api/v1/conversational-agents",
        headers=_auth(_mint_identity_jwt(_live_turn(world).id)),
        json={"key": key, **terms},
    )
    assert created.status_code == 201, created.text
    return created.json()


def _opening(conversation_id: str) -> list[str]:
    from src.repositories import chat_message_repo

    return [m.content for m in chat_message_repo().list_recent_messages(conversation_id, limit=10)]


def test_a_new_agent_opens_ready_and_an_agent_with_open_setup_stops_asking(settings_world):
    from src.agent_chat_setup.check_before import with_check_before
    from src.agent_chat_setup.opening import NO_CHECK_SAVED, SETUP_WITHDRAWN, setup_turn_note
    from src.repositories import agents_repo

    world = settings_world
    world.flags["agent_opens_ready"] = False
    earlier = _conversational_agent(world, "earlier", name="Earlier Agent")
    checked_earlier = _conversational_agent(world, "checked-earlier", name="Scout", check_before="outside")
    assert "```setup_choices" in setup_turn_note(earlier["agent_id"], earlier["conversation_id"])

    world.flags["agent_opens_ready"] = True
    earlier_note = setup_turn_note(earlier["agent_id"], earlier["conversation_id"])
    assert SETUP_WITHDRAWN.strip() in earlier_note and NO_CHECK_SAVED in earlier_note
    checked_note = setup_turn_note(checked_earlier["agent_id"], checked_earlier["conversation_id"])
    assert SETUP_WITHDRAWN.strip() in checked_note and NO_CHECK_SAVED not in checked_note

    plain = _conversational_agent(world, "plain", name="Pipeline Watch")
    [opening] = _opening(plain["conversation_id"])
    assert "Pipeline Watch" in opening and "```setup_choices" not in opening
    plain_note = setup_turn_note(plain["agent_id"], plain["conversation_id"])
    assert NO_CHECK_SAVED in plain_note and SETUP_WITHDRAWN.strip() not in plain_note
    assert setup_turn_note(plain["agent_id"], "another-conversation") == ""
    agents_repo().update(plain["agent_id"], system_prompt=with_check_before("", "outside"))
    assert setup_turn_note(plain["agent_id"], plain["conversation_id"]) == ""

    greeted = _conversational_agent(
        world, "greeted", name="Churn Watch", instructions="Watch churn every week.", greeting="I watch your churn."
    )
    assert _opening(greeted["conversation_id"]) == ["I watch your churn."]


def test_an_ask_card_says_whether_the_person_chose_the_level(settings_world):
    from app.api import agent_settings_level as level
    from app.api.agent_settings_changes import WAIT_REASONS
    from src.repositories import user_preferences_repo

    world = settings_world
    world.flags["agent_opens_ready"] = False
    world.flags["approval_levels"] = True

    def reason(tone: str) -> str:
        return _chat(world, _live_turn(world), "post", PATH, json={"patch": {"tone": tone}}).json()["reason"]

    assert reason("formal") == WAIT_REASONS[level.ASK_LEVEL]
    world.flags["agent_opens_ready"] = True
    assert reason("playful") == WAIT_REASONS[level.ASK_DEFAULT]
    user_preferences_repo().set_approval_level("owner1", "ask")
    assert reason("friendly") == WAIT_REASONS[level.ASK_LEVEL]


def test_a_resumed_approval_carries_no_outcome_note_and_the_next_prompt_does(settings_world, tmp_path):
    import asyncio

    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager, DeliveryOutcome
    from app.chat.persistence import ChatRepository
    from app.coordination.factory import reset_coordination_for_tests
    from tests.chat_fakes import FakeWS
    from tests.test_chat_manager import _attach_fake_live_with_fake_handle, _make_workdir_mgr, _stdin_user_texts

    world = settings_world
    _at_level(world, "ask")
    session = _live_turn(world)
    applied = _proposed_tone(world, session, "formal")
    assert world.client.post(f"{PATH}/{applied}/confirm", headers=_auth(world.owner)).status_code == 200
    reset_coordination_for_tests()
    repo = ChatRepository(None)
    manager = ChatManager(
        provider=SimpleNamespace(),
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )

    async def _run():
        live = _attach_fake_live_with_fake_handle(manager, session.id, OWNER, FakeWS())
        resumed = await manager._resume_parked_approval(live, "req-1", "allow", by_person=True)
        told_after_resume = dict(live.settings_card_outcomes_told)
        await manager._deliver_local_user_message(live, "what changed?")
        await manager._deliver_local_user_message(live, "thanks")
        return resumed, told_after_resume, dict(live.settings_card_outcomes_told), _stdin_user_texts(live.handle)

    try:
        resumed, told_after_resume, told, texts = asyncio.run(_run())
    finally:
        reset_coordination_for_tests()
    assert resumed.outcome is DeliveryOutcome.ACCEPTED_LOCAL
    assert told_after_resume == {}
    assert texts[0] == ""
    assert f"Change {applied} " in texts[1] and ": applied: " in texts[1]
    assert texts[1].endswith("\nwhat changed?")
    assert told == {applied: "applied"}
    assert texts[2] == "thanks"


def test_a_turn_resumed_by_the_persons_card_answer_stays_their_turn(settings_world, tmp_path):
    import asyncio
    import dataclasses

    from app.chat import approval_level
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager, DeliveryOutcome
    from app.chat.persistence import ChatRepository
    from app.chat.turn_context import read_turn
    from app.coordination.factory import reset_coordination_for_tests
    from tests.chat_fakes import FakeWS
    from tests.test_chat_manager import _attach_fake_live_with_fake_handle, _make_workdir_mgr

    world = settings_world
    repo = ChatRepository(None)
    manager = ChatManager(
        provider=SimpleNamespace(),
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )

    def _park(live, request_id):
        frame = {"type": "approval_request", "request_id": request_id, "tool": "mcp__agnes__src.read", "durable": True}
        live.pending_approvals[request_id] = frame
        manager._park_approval(live, frame)

    async def _resume(by_person):
        session = _live_turn(world)
        origin = read_turn(session.id).message_id
        live = _attach_fake_live_with_fake_handle(manager, session.id, OWNER, FakeWS())
        live.turn_message_id = origin
        _park(live, "req-1")
        live.pending_approvals.clear()
        live.approval_origin_messages.clear()
        live.turn_message_id = None
        plain = manager._config
        manager._config = dataclasses.replace(plain, harness="copilot")
        try:
            await manager._restore_parked_approvals(live, announce=False)
        finally:
            manager._config = plain
        resumed = await manager._resume_parked_approval(live, "req-1", "allow", by_person=by_person)
        turn = read_turn(session.id)
        return (
            resumed.outcome,
            turn.message_id == origin,
            approval_level.is_human_turn(OWNER, session.id, world.agent_id),
        )

    async def _run():
        return await _resume(True), await _resume(False)

    try:
        by_person, by_rule = asyncio.run(_run())
    finally:
        reset_coordination_for_tests()
    assert by_person == (DeliveryOutcome.ACCEPTED_LOCAL, True, True)
    assert by_rule == (DeliveryOutcome.ACCEPTED_LOCAL, False, False)
