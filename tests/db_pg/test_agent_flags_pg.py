from __future__ import annotations

import contextlib
import uuid
from types import SimpleNamespace

import pytest

OWNER = "analyst@test.com"
OWNER_ID = "analyst1"
CONTROLLER = "controller@test.com"
CONTROLLER_ID = "controller1"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("agent flags are Postgres-only")
    from app import switches
    from app.auth.jwt import create_access_token
    from app.chat.types import Surface
    from src.repositories import (
        agent_runs_repo,
        agents_repo,
        chat_session_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    real = switches.switch_value
    flags = {"agent_flags": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    users_repo().create(id=CONTROLLER_ID, email=CONTROLLER, name="Cora Controller")
    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
    finance = user_groups_repo().create(name=f"finance-{uuid.uuid4().hex[:6]}", description="", created_by="test")
    finance_id = finance["id"] if isinstance(finance, dict) else finance
    user_group_members_repo().add_member(CONTROLLER_ID, finance_id, source="admin")
    with contextlib.suppress(Exception):
        everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
        user_group_members_repo().add_member(OWNER_ID, everyone["id"], source="system_seed")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id=OWNER_ID, name="Close", slug="close", status="ready")
    resource_grants_repo().create(finance_id, "agent", agent_id, assigned_by="test")
    session = chat_session_repo().create_session(user_email=OWNER, surface=Surface.API, agent_id=agent_id)
    controller_session = chat_session_repo().create_session(
        user_email=CONTROLLER, surface=Surface.API, agent_id=agent_id
    )
    run_id = f"run_{uuid.uuid4().hex[:10]}"
    agent_runs_repo().open_run(run_id, agent_id, OWNER_ID, "schedule", "go", status="running", session_id=session.id)
    return SimpleNamespace(
        client=seeded_app_both["client"],
        flags=flags,
        agent_id=agent_id,
        run_id=run_id,
        finance=finance_id,
        session=_auth(
            create_access_token(OWNER_ID, OWNER, extra_claims={"scope": "chat", "chat_session_id": session.id})
        ),
        controller_session=_auth(
            create_access_token(
                CONTROLLER_ID, CONTROLLER, extra_claims={"scope": "chat", "chat_session_id": controller_session.id}
            )
        ),
        owner=_auth(seeded_app_both["analyst_token"]),
        admin=_auth(seeded_app_both["admin_token"]),
        controller=_auth(create_access_token(CONTROLLER_ID, CONTROLLER)),
        stranger=_auth(create_access_token("stranger1", "stranger@test.com")),
    )


def _flag(**overrides):
    return {
        "key": "bank:2026-10:4411",
        "title": "A payment of 1.2M CZK to supplier X looks like a duplicate of invoice Y",
        "body": "I propose to hold it.",
        "document_number": "FV-2026-1042",
        "report": "balance_sheet",
        "line": "Trade payables",
        **overrides,
    }


def _inbox(client, headers):
    resp = client.get("/api/notifications", headers=headers)
    assert resp.status_code == 200, resp.text
    return [i for i in resp.json()["items"] if i["kind"] == "agent_flag"]


def test_a_run_flags_its_owner_and_resolves_it(world):
    raised = world.client.post("/api/v1/agent-flags", json=_flag(), headers=world.session)
    assert raised.status_code == 200, raised.text
    flag = raised.json()
    assert (flag["outcome"], flag["delivered_to"], flag["to"]["id"]) == ("created", 1, OWNER_ID)
    assert flag["run_url"] == f"/agents?open={world.agent_id}&run={world.run_id}"

    [item] = _inbox(world.client, world.owner)
    assert item["needs_you"] and item["target_id"] == flag["id"] and item["url"] == flag["run_url"]
    again = world.client.post("/api/v1/agent-flags", json=_flag(), headers=world.session)
    assert again.json()["outcome"] == "unchanged"

    listed = world.client.get("/api/v1/agent-flags?report=balance_sheet", headers=world.owner).json()["data"]
    assert [f["id"] for f in listed] == [flag["id"]]

    done = world.client.post(
        f"/api/v1/agent-flags/{flag['key']}/resolve", json={"resolution": "Payment held"}, headers=world.session
    )
    assert done.status_code == 200, done.text
    assert done.json()["outcome"] == "resolved"
    [item] = _inbox(world.client, world.owner)
    assert not item["needs_you"] and item["resolution"] == "Payment held"
    reopened = world.client.post("/api/v1/agent-flags", json=_flag(), headers=world.session)
    assert reopened.json()["outcome"] == "reopened"
    assert _inbox(world.client, world.owner)[0]["needs_you"]


def test_only_the_owner_and_shared_groups_can_be_flagged(world):
    stranger = world.client.post("/api/v1/agent-flags", json=_flag(to_email="stranger@test.com"), headers=world.session)
    assert stranger.status_code == 403 and stranger.json()["detail"]["code"] == "flag_recipient_not_allowed"
    unknown_group = world.client.post("/api/v1/agent-flags", json=_flag(to_group="Admin"), headers=world.session)
    assert unknown_group.status_code == 403

    group = world.client.post(
        "/api/v1/agent-flags", json=_flag(key="bank:2", to_group=world.finance), headers=world.session
    )
    assert group.status_code == 200, group.text
    assert group.json()["to"]["type"] == "group"
    assert [i["target_id"] for i in _inbox(world.client, world.controller)] == [group.json()["id"]]
    seen = world.client.get(f"/api/v1/agent-flags/{group.json()['id']}", headers=world.controller)
    assert seen.status_code == 200 and seen.json()["run_url"] is None
    assert _inbox(world.client, world.controller)[0]["url"] is None
    assert world.client.get(f"/api/v1/agent-flags/{group.json()['id']}", headers=world.stranger).status_code == 404

    person = world.client.post(
        "/api/v1/agent-flags", json=_flag(key="bank:3", to_email=CONTROLLER), headers=world.session
    )
    assert person.status_code == 200, person.text

    outside = world.client.post("/api/v1/agent-flags", json=_flag(key="bank:4"), headers=world.owner)
    assert outside.status_code == 403


def test_switch_off_refuses_the_api_and_hides_the_tools(world):
    from app.api.mcp.foundation_tools import feature_hidden_tool_names

    assert not {"flag_raise", "flag_resolve", "flags_list", "flag_get"} & feature_hidden_tool_names()
    world.flags["agent_flags"] = False
    off = world.client.post("/api/v1/agent-flags", json=_flag(), headers=world.session)
    assert off.status_code == 404 and off.json()["detail"]["code"] == "agent_flags_disabled"
    assert {"flag_raise", "flag_resolve", "flags_list", "flag_get"} <= feature_hidden_tool_names()


def test_another_persons_flag_stays_theirs_and_the_inbox_follows_the_flag(world):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import notifications_inbox_repo

    owners = world.client.post("/api/v1/agent-flags", json=_flag(), headers=world.session).json()
    taken = world.client.post("/api/v1/agent-flags", json=_flag(title="Overwrite"), headers=world.controller_session)
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "flag_key_in_use"
    hidden = world.client.post(f"/api/v1/agent-flags/{owners['id']}/resolve", json={}, headers=world.controller_session)
    assert hidden.status_code == 404

    notifications_inbox_repo().prune_older_than(0)
    assert _inbox(world.client, world.owner)[0]["needs_you"]
    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM notifications WHERE target_id = :t"), {"t": owners["id"]})
    again = world.client.post("/api/v1/agent-flags", json=_flag(), headers=world.session).json()
    assert again["outcome"] == "unchanged" and _inbox(world.client, world.owner)[0]["needs_you"]

    group = world.client.post(
        "/api/v1/agent-flags", json=_flag(key="bank:9", to_group=world.finance), headers=world.session
    ).json()
    deleted = world.client.delete(f"/api/admin/groups/{world.finance}", headers=world.admin)
    assert deleted.status_code == 204, deleted.text
    [item] = _inbox(world.client, world.controller)
    assert item["target_id"] == group["id"] and not item["needs_you"]
    kept = world.client.get(f"/api/v1/agent-flags/{group['id']}", headers=world.owner).json()
    assert kept["state"] == "resolved" and kept["resolution"] == "The group this was sent to was deleted"


def test_a_flag_names_its_company_on_the_flag_and_in_the_inbox(world):
    raised = world.client.post(
        "/api/v1/agent-flags",
        json=_flag(entity="ACME-CZ", entity_label="Acme CZ", check="Bank"),
        headers=world.session,
    ).json()
    assert (raised["entity"], raised["entity_label"]) == ("ACME-CZ", "Acme CZ")
    [item] = _inbox(world.client, world.owner)
    # The company leads the Inbox title; the line under it names the agent and the document.
    assert item["title"].startswith("Acme CZ · ")
    assert item["body"].startswith("Close · FV-2026-1042")


def test_a_person_dismisses_with_a_reason_and_it_stays_dismissed_until_it_changes(world):
    flag = world.client.post("/api/v1/agent-flags", json=_flag(to_group=world.finance), headers=world.session).json()
    gone = world.client.post(
        f"/api/v1/agent-flags/{flag['id']}/dismiss", json={"reason": "Fixed at the source"}, headers=world.controller
    )
    assert gone.status_code == 200, gone.text
    body = gone.json()
    assert (body["outcome"], body["state"], body["resolution"]) == ("dismissed", "resolved", "Fixed at the source")
    assert body["resolved_by"] == {"type": "person", "id": CONTROLLER_ID, "name": "Cora Controller"}
    [item] = _inbox(world.client, world.controller)
    assert not item["needs_you"] and item["resolution"] == "Dismissed by Cora Controller: Fixed at the source"

    same = world.client.post("/api/v1/agent-flags", json=_flag(to_group=world.finance), headers=world.session).json()
    assert (same["outcome"], same["state"], same["resolution"]) == ("kept_dismissed", "resolved", "Fixed at the source")
    assert not _inbox(world.client, world.controller)[0]["needs_you"]

    changed = world.client.post(
        "/api/v1/agent-flags", json=_flag(to_group=world.finance, body="It is still unpaid."), headers=world.session
    ).json()
    assert (changed["outcome"], changed["state"]) == ("reopened", "open")
    assert changed["back_again"]["reason"] == "Fixed at the source"
    assert changed["back_again"]["by"]["name"] == "Cora Controller"
    assert _inbox(world.client, world.controller)[0]["needs_you"]

    world.client.post(f"/api/v1/agent-flags/{flag['key']}/resolve", json={}, headers=world.session)
    later = world.client.post("/api/v1/agent-flags", json=_flag(to_group=world.finance), headers=world.session).json()
    assert later["outcome"] == "reopened" and later["back_again"] is None


def test_undo_reopens_only_for_the_person_who_dismissed(world):
    flag = world.client.post("/api/v1/agent-flags", json=_flag(to_group=world.finance), headers=world.session).json()
    world.client.post(f"/api/v1/agent-flags/{flag['id']}/dismiss", json={"reason": "Not a problem"}, headers=world.controller)
    not_mine = world.client.post(f"/api/v1/agent-flags/{flag['id']}/undo-dismiss", headers=world.owner)
    assert not_mine.status_code == 404
    back = world.client.post(f"/api/v1/agent-flags/{flag['id']}/undo-dismiss", headers=world.controller)
    assert back.status_code == 200, back.text
    assert (back.json()["outcome"], back.json()["state"], back.json()["back_again"]) == ("reopened", "open", None)
    assert _inbox(world.client, world.controller)[0]["needs_you"]
    twice = world.client.post(f"/api/v1/agent-flags/{flag['id']}/undo-dismiss", headers=world.controller)
    assert twice.status_code == 409 and twice.json()["detail"]["code"] == "flag_not_dismissed_by_you"


def test_a_blocker_cant_be_dismissed_and_strangers_cant_touch_it(world):
    blocker = world.client.post(
        "/api/v1/agent-flags", json=_flag(key="data:2026-11:gap", blocks_close=True), headers=world.session
    ).json()
    refused = world.client.post(
        f"/api/v1/agent-flags/{blocker['id']}/dismiss", json={"reason": "Not a problem"}, headers=world.owner
    )
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "flag_blocks_close"
    plain = world.client.post("/api/v1/agent-flags", json=_flag(), headers=world.session).json()
    stranger = world.client.post(
        f"/api/v1/agent-flags/{plain['id']}/dismiss", json={"reason": "Not a problem"}, headers=world.stranger
    )
    assert stranger.status_code == 404
    empty = world.client.post(f"/api/v1/agent-flags/{plain['id']}/dismiss", json={"reason": " "}, headers=world.owner)
    assert empty.status_code == 422


def test_an_agent_session_cant_dismiss_on_the_persons_behalf(world):
    flag = world.client.post("/api/v1/agent-flags", json=_flag(), headers=world.session).json()
    refused = world.client.post(
        f"/api/v1/agent-flags/{flag['id']}/dismiss", json={"reason": "Not a problem"}, headers=world.session
    )
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "flags_require_person"
    undo = world.client.post(f"/api/v1/agent-flags/{flag['id']}/undo-dismiss", headers=world.session)
    assert undo.status_code == 403


def test_the_agent_resolving_clears_a_dismissal_so_a_later_return_reaches_people(world):
    flag = world.client.post("/api/v1/agent-flags", json=_flag(), headers=world.session).json()
    world.client.post(f"/api/v1/agent-flags/{flag['id']}/dismiss", json={"reason": "Not a problem"}, headers=world.owner)
    gone = world.client.post(f"/api/v1/agent-flags/{flag['key']}/resolve", json={"resolution": "Paid"}, headers=world.session)
    assert gone.status_code == 200 and gone.json()["resolved_by"] == {"type": "agent", "id": None, "name": None}
    again = world.client.post("/api/v1/agent-flags", json=_flag(), headers=world.session).json()
    assert (again["outcome"], again["state"], again["back_again"]) == ("reopened", "open", None)
    assert _inbox(world.client, world.owner)[0]["needs_you"]
