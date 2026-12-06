from __future__ import annotations

import contextlib
import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from tests.helpers.auth import mint_mcp_oauth_token

pytestmark = pytest.mark.pg_only

OWNER = "owner@test.com"
GRANTEE = "grantee@test.com"
TERMS = {
    "name": "Morning warning",
    "schedule": "cron 0 9 * * 1-5",
    "prompt": "Warn me about open invoices.",
    "tools": [],
}
PROPOSALS = "/api/v1/agent-schedule-proposals"
LIST = "/api/v1/agent-schedule-proposals/schedules"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _chat_credential(user_id: str, email: str, session_id: str) -> str:
    return mint_mcp_oauth_token(user_id, email, chat_session_id=session_id)


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("schedule proposals are Postgres-only")
    from app import switches
    from app.auth.jwt import create_access_token
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    real = switches.switch_value
    flags = {
        name: True for name in ("autonomous_agent", "agent_conversations", "agent_topics", "agent_job_durable_runs")
    }
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    for uid, email in (("owner1", OWNER), ("grantee1", GRANTEE)):
        users_repo().create(id=uid, email=email, name=uid)
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    for uid in ("owner1", "grantee1"):
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Biller", slug="biller", status="ready")
    resource_grants_repo().create(everyone["id"], "agent", agent_id, assigned_by="admin1")
    return SimpleNamespace(
        client=seeded_app_both["client"],
        flags=flags,
        agent_id=agent_id,
        owner=create_access_token("owner1", OWNER),
        grantee=create_access_token("grantee1", GRANTEE),
    )


@pytest.fixture(autouse=True)
def _asks_by_default(world):
    world.flags["approval_levels"] = True
    _level("ask")


def _level(level: str) -> None:
    from src.repositories import user_preferences_repo

    user_preferences_repo().set_approval_level("owner1", level)


def _undo(world, proposal_id, credential=None):
    return world.client.post(f"/api/v1/schedule-proposals/{proposal_id}/undo", headers=_auth(credential or world.owner))


def _live_turn(world, *, email=OWNER, user_id="owner1", surface="web", **extra):
    from app.chat.turn_context import TurnRecord, publish_turn
    from app.chat.types import Surface
    from src.repositories import chat_message_repo, chat_session_repo

    session = chat_session_repo().create_session(
        user_email=email, surface=Surface(surface), agent_id=world.agent_id, **extra
    )
    turn_id = f"turn_{uuid.uuid4().hex[:10]}"
    message = chat_message_repo().append_message(
        session_id=session.id,
        role="user",
        content="warn me every working day at 9:00",
        sender_email=email,
        turn_id=turn_id,
    )
    publish_turn(
        session.id,
        TurnRecord(
            turn_id=turn_id,
            trace_id=None,
            span_id=None,
            started_at=datetime.now(UTC).isoformat(),
            user_id=user_id,
            agent_id=world.agent_id,
            surface=surface,
            workload="chat",
            message_id=message.id,
        ),
    )
    return session


def _propose(world, session, *, email=OWNER, user_id="owner1", **terms):
    credential = _chat_credential(user_id, email, session.id)
    return world.client.post(PROPOSALS, json={**TERMS, **terms}, headers=_auth(credential))


def _viewable_foreign_app() -> None:
    from src.repositories import data_apps_repo, resource_grants_repo, user_groups_repo

    app_id = data_apps_repo().create(slug="shared", name="Shared", owner_user_id="grantee1")
    data_apps_repo().record_deploy(app_id, "sha1")
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    resource_grants_repo().create(everyone["id"], "data_app", "shared", assigned_by="test")


def _settled(world, response) -> dict:
    body = response.json()
    if body["status"] != "pending":
        return body
    return _confirm(world, body["id"]).json()["proposal"]


def _expire(proposal_id: str) -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_schedule_proposals SET expires_at = :t WHERE id = :id"),
            {"t": datetime.now(UTC) - timedelta(minutes=1), "id": proposal_id},
        )


def test_the_owner_asks_in_chat_and_only_their_browser_click_creates_the_schedule(world):
    from src.repositories import agent_schedules_repo

    session = _live_turn(world)
    proposed = _propose(world, session, timezone="Europe/Prague")
    assert proposed.status_code == 201
    body = proposed.json()
    assert body["status"] == "pending" and body["timezone"] == "Europe/Prague"
    assert body["confirm_url"].endswith(f"/agents/schedule-proposals/{body['id']}")
    assert len(body["next_runs"]) == 3
    assert agent_schedules_repo().list_for_agent(world.agent_id) == []

    url = f"/api/v1/schedule-proposals/{body['id']}"
    assert world.client.get(url, headers=_auth(world.owner)).json()["prompt"] == TERMS["prompt"]
    confirmed = world.client.post(f"{url}/confirm", headers=_auth(world.owner))
    assert confirmed.status_code == 200 and confirmed.json()["applied"] is True
    schedule = confirmed.json()["schedule"]
    assert schedule["timezone"] == "Europe/Prague" and schedule["schedule"] == TERMS["schedule"]

    again = world.client.post(f"{url}/confirm", headers=_auth(world.owner))
    assert again.status_code == 200 and again.json()["applied"] is False
    assert again.json()["schedule"]["id"] == schedule["id"]
    assert len(agent_schedules_repo().list_for_agent(world.agent_id)) == 1

    agent_schedules_repo().delete(schedule["id"])
    after_delete = world.client.post(f"{url}/confirm", headers=_auth(world.owner))
    assert after_delete.json()["schedule"] is None
    assert agent_schedules_repo().list_for_agent(world.agent_id) == []


def test_a_proposal_is_refused_unless_the_owner_is_typing_in_their_own_web_chat(world):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    shared_turn = _live_turn(world, email=GRANTEE, user_id="grantee1")
    not_owner = _propose(world, shared_turn, email=GRANTEE, user_id="grantee1")
    assert not_owner.status_code == 403 and not_owner.json()["detail"]["code"] == "not_your_agent"

    for surface in ("slack_dm", "api"):
        off_web = _propose(world, _live_turn(world, surface=surface))
        assert off_web.status_code == 403 and off_web.json()["detail"]["code"] == "human_turn_required"

    parent = chat_session_repo().create_session(user_email=OWNER, surface=Surface.WEB, agent_id=world.agent_id)
    delegated = _propose(world, _live_turn(world, delegated_from=parent.id, delegation_depth=1))
    assert delegated.status_code == 403 and delegated.json()["detail"]["code"] == "human_turn_required"

    plain = world.client.post(PROPOSALS, json=TERMS, headers=_auth(world.owner))
    assert plain.status_code == 403 and plain.json()["detail"]["code"] == "post_requires_agent_session"


def test_confirm_and_decline_refuse_every_credential_that_is_not_the_owners_browser(world):
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo, agent_schedules_repo

    session = _live_turn(world)
    proposal_id = _propose(world, session).json()["id"]
    token_id = str(uuid.uuid4())
    pat = create_access_token(user_id="owner1", email=OWNER, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id="owner1",
        name="pat",
        token_hash=hashlib.sha256(pat.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
    )
    credentials = {
        "chat session": _chat_credential("owner1", OWNER, session.id),
        "personal access token": pat,
        "other person": world.grantee,
    }
    for label, credential in credentials.items():
        for action in ("confirm", "decline"):
            response = world.client.post(
                f"/api/v1/schedule-proposals/{proposal_id}/{action}", headers=_auth(credential)
            )
            assert response.status_code in (403, 404), label
    assert agent_schedules_repo().list_for_agent(world.agent_id) == []
    assert (
        world.client.get(f"/api/v1/schedule-proposals/{proposal_id}", headers=_auth(world.owner)).json()["status"]
        == "pending"
    )


def test_an_expired_or_declined_proposal_cannot_be_confirmed(world):
    session = _live_turn(world)
    expired_id = _propose(world, session, name="Expiring").json()["id"]
    _expire(expired_id)
    expired = world.client.post(f"/api/v1/schedule-proposals/{expired_id}/confirm", headers=_auth(world.owner))
    assert expired.status_code == 409 and expired.json()["detail"]["code"] == "proposal_expired"

    declined_id = _propose(world, session, name="Declined").json()["id"]
    declined = world.client.post(f"/api/v1/schedule-proposals/{declined_id}/decline", headers=_auth(world.owner))
    assert declined.status_code == 200 and declined.json()["status"] == "declined"
    late = world.client.post(f"/api/v1/schedule-proposals/{declined_id}/confirm", headers=_auth(world.owner))
    assert late.status_code == 409 and late.json()["detail"]["code"] == "proposal_declined"


def test_the_twenty_schedule_cap_and_the_pending_limit_hold(world):
    from src.repositories import agent_schedules_repo

    session = _live_turn(world)
    for index in range(5):
        assert _propose(world, session, name=f"Pending {index}").status_code == 201
    sixth = _propose(world, session, name="Pending 5")
    assert sixth.status_code == 429 and sixth.json()["detail"]["code"] == "too_many_pending_proposals"

    for index in range(20):
        agent_schedules_repo().create(
            id=f"s{index}", agent_id=world.agent_id, name=f"existing {index}", schedule="daily 07:00", prompt="p"
        )
    from src.repositories import agent_schedule_proposals_repo

    first = agent_schedule_proposals_repo().get(_pending_rows(world.agent_id)[0]["id"])
    capped = world.client.post(f"/api/v1/schedule-proposals/{first['id']}/confirm", headers=_auth(world.owner))
    assert capped.status_code == 400 and capped.json()["detail"]["code"] == "schedule_limit"
    assert agent_schedules_repo().count_for_agent(world.agent_id) == 20


def _pending_rows(agent_id: str) -> list[dict]:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(
            sa.text("SELECT id FROM agent_schedule_proposals WHERE agent_id = :a AND status = 'pending'"),
            {"a": agent_id},
        ).mappings()
        return [dict(r) for r in rows]


def test_a_draft_agent_and_a_taken_name_are_refused(world):
    from src.repositories import agent_schedules_repo, agents_repo

    session = _live_turn(world)
    proposal_id = _propose(world, session).json()["id"]
    agent_schedules_repo().create(
        id="s-taken", agent_id=world.agent_id, name=TERMS["name"], schedule="daily 07:00", prompt="p"
    )
    taken = world.client.post(f"/api/v1/schedule-proposals/{proposal_id}/confirm", headers=_auth(world.owner))
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "schedule_name_taken"

    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE agents SET status = 'draft' WHERE id = :a"), {"a": world.agent_id})
    assert agents_repo().get_by_id(world.agent_id)["status"] == "draft"
    draft = _propose(world, session, name="Another")
    assert draft.status_code == 409 and draft.json()["detail"]["code"] == "agent_is_draft"


def test_a_schedule_set_up_in_a_default_agent_chat_reports_its_runs_into_that_chat(world, monkeypatch):
    from app.chat import copilot_background_runs
    from src import session_purge
    from src.repositories import (
        agent_runs_repo,
        agent_schedules_repo,
        agents_repo,
        chat_message_repo,
        chat_session_repo,
    )

    default = agents_repo().get_or_create_default("owner1")
    world.agent_id = default["id"]
    monkeypatch.setattr(copilot_background_runs, "enabled", lambda config=None: False)
    assert _propose(world, _live_turn(world)).json()["detail"]["code"] == "default_agent"

    monkeypatch.setattr(copilot_background_runs, "enabled", lambda config=None: True)
    session = _live_turn(world)
    proposed = _propose(world, session)
    assert proposed.status_code == 201
    url = f"/api/v1/schedule-proposals/{proposed.json()['id']}/confirm"
    schedule_id = world.client.post(url, headers=_auth(world.owner)).json()["schedule"]["id"]

    def run_now() -> str:
        started = world.client.post(
            f"/api/v1/agents/{default['slug']}/schedules/{schedule_id}/runs", headers=_auth(world.owner)
        )
        assert started.status_code == 202, started.text
        return started.json()["run_id"]

    def listed(chat_id: str) -> list[str]:
        runs = world.client.get(
            f"/api/chat/agents/{world.agent_id}/runs", params={"session_id": chat_id}, headers=_auth(world.owner)
        )
        return [item["run_id"] for item in runs.json()["items"]]

    first = run_now()
    assert listed(session.id) == [first]
    assert listed(_live_turn(world).id) == []
    found = world.client.get(f"/api/chat/agents/{world.agent_id}/runs/{first}/conversation", headers=_auth(world.owner))
    assert found.json()["session_id"] == session.id

    assert agent_runs_repo().mark_running(first)
    assert agent_runs_repo().close_run(first, "succeeded")
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE jobs SET status = 'done' WHERE id = :id"), {"id": agent_runs_repo().get(first)["job_id"]}
        )
    assert chat_session_repo().hard_delete_session(session.id, require_archived=False)
    session_purge.purge_chat_sessions([session.id], owner_user_id="owner1")
    second = run_now()
    home = agent_schedules_repo().get(schedule_id)["home_session_id"]
    assert home not in (None, session.id)
    assert listed(home) == [second]
    assert [m.role for m in chat_message_repo().list_messages(home)] == ["assistant"]

    agent_schedules_repo().delete(schedule_id)
    kept = world.client.get(
        f"/api/chat/agents/{world.agent_id}/runs", params={"session_id": home}, headers=_auth(world.owner)
    ).json()["items"]
    assert [(item["run_id"], item["schedule_id"], item["schedule_name"]) for item in kept] == [
        (second, schedule_id, None)
    ]


def test_a_former_owner_cannot_reread_a_created_schedule_and_erasure_removes_proposals(world):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import agent_schedule_proposals_repo
    from src.session_purge import purge_user

    session = _live_turn(world)
    proposal_id = _propose(world, session).json()["id"]
    url = f"/api/v1/schedule-proposals/{proposal_id}/confirm"
    assert world.client.post(url, headers=_auth(world.owner)).status_code == 200

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE agents SET owner_user_id = 'grantee1' WHERE id = :a"), {"a": world.agent_id})
    former = world.client.post(url, headers=_auth(world.owner))
    assert former.status_code == 404 and "schedule" not in former.json()
    assert world.client.get(f"/api/v1/schedule-proposals/{proposal_id}", headers=_auth(world.owner)).status_code == 404

    purge_user("owner1", OWNER, [])
    assert agent_schedule_proposals_repo().get(proposal_id) is None


def _seed_schedule(world, id="s-morning", name="Morning report", schedule="daily 09:00", **extra):
    from src.repositories import agent_schedules_repo

    agent_schedules_repo().create(
        id=id,
        agent_id=world.agent_id,
        name=name,
        schedule=schedule,
        prompt="Report on yesterday.",
        timezone="Europe/Prague",
        **extra,
    )


def _post_proposal(world, credential, **body):
    return world.client.post(PROPOSALS, json=body, headers=_auth(credential))


def _confirm(world, proposal_id):
    return world.client.post(f"/api/v1/schedule-proposals/{proposal_id}/confirm", headers=_auth(world.owner))


def test_the_owner_changes_pauses_resumes_and_deletes_a_schedule_from_chat(world):
    from src.repositories import agent_schedules_repo

    schedules = agent_schedules_repo()
    _seed_schedule(world)
    credential = _chat_credential("owner1", OWNER, _live_turn(world).id)

    listed = world.client.get(LIST, headers=_auth(credential))
    assert listed.status_code == 200
    row = listed.json()["schedules"][0]
    assert row["id"] == "s-morning" and row["enabled"] is True and row["next_run_at"] and row["next_run_local"]

    changed = _post_proposal(world, credential, action="update", schedule_id="s-morning", schedule="daily 08:16")
    assert changed.status_code == 201
    body = changed.json()
    assert body["changed_fields"] == ["schedule"] and body["timezone"] == "Europe/Prague"
    assert body["before"]["schedule"] == "daily 09:00" and body["after"]["schedule"] == "daily 08:16"
    assert len(body["next_runs"]) == 3
    assert schedules.get("s-morning")["schedule"] == "daily 09:00"
    applied = _confirm(world, body["id"])
    assert applied.status_code == 200 and applied.json()["applied"] is True
    stored = schedules.get("s-morning")
    assert stored["schedule"] == "daily 08:16" and stored["config_revision"] == 2
    assert stored["name"] == "Morning report" and stored["timezone"] == "Europe/Prague"
    assert len(schedules.list_for_agent(world.agent_id)) == 1

    schedules.create(id="s-legacy", agent_id=world.agent_id, name="Legacy", schedule="every 6h", prompt="Old prompt.")
    anchor = schedules.get("s-legacy")["last_run_at"]
    legacy = _post_proposal(world, credential, action="update", schedule_id="s-legacy", prompt="New prompt.").json()
    assert _confirm(world, legacy["id"]).status_code == 200
    kept = schedules.get("s-legacy")
    assert kept["prompt"] == "New prompt." and kept["last_run_at"] == anchor
    schedules.delete("s-legacy")

    paused = _post_proposal(world, credential, action="pause", schedule_id="s-morning").json()
    assert paused["next_runs"] == []
    assert _confirm(world, paused["id"]).json()["proposal"]["status"] == "applied"
    assert schedules.get("s-morning")["enabled"] is False
    again = _post_proposal(world, credential, action="pause", schedule_id="s-morning")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "schedule_already_paused"

    resumed = _post_proposal(world, credential, action="resume", schedule_id="s-morning").json()
    assert len(resumed["next_runs"]) == 3
    assert _confirm(world, resumed["id"]).status_code == 200
    assert schedules.get("s-morning")["enabled"] is True and schedules.get("s-morning")["config_revision"] == 4

    deleted = _post_proposal(world, credential, action="delete", schedule_id="s-morning").json()
    assert deleted["next_runs"] == [] and deleted["after"] is None
    confirmed = _confirm(world, deleted["id"])
    assert confirmed.json()["schedule"] is None and confirmed.json()["proposal"]["status"] == "applied"
    assert schedules.get("s-morning") is None

    history = world.client.get(LIST, headers=_auth(credential)).json()
    assert history["schedules"] == []
    assert {p["action"] for p in history["proposals"]} == {"update", "pause", "resume", "delete"}
    assert all(p["status"] == "applied" for p in history["proposals"])


def test_changing_existing_schedules_needs_the_switch_the_owner_and_a_live_web_turn(world):
    from src.repositories import agent_pauses_repo, agent_schedules_repo

    _seed_schedule(world)
    session = _live_turn(world)
    credential = _chat_credential("owner1", OWNER, session.id)

    world.flags["autonomous_agent"] = False
    for body in (
        {"action": "pause", "schedule_id": "s-morning"},
        {"action": "update", "schedule_id": "s-morning", "name": "Renamed"},
        {"action": "delete", "schedule_id": "s-morning"},
    ):
        refused = _post_proposal(world, credential, **body)
        assert refused.status_code == 409 and refused.json()["detail"]["code"] == "schedule_management_disabled"
    assert world.client.get(LIST, headers=_auth(credential)).status_code == 409
    assert _post_proposal(world, credential, **TERMS).status_code == 201

    world.flags["autonomous_agent"] = True
    outstanding = _post_proposal(world, credential, action="pause", schedule_id="s-morning").json()
    world.flags["autonomous_agent"] = False
    blocked = _confirm(world, outstanding["id"])
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "schedule_management_disabled"
    assert agent_schedules_repo().get("s-morning")["enabled"] is True

    world.flags["autonomous_agent"] = True
    by_agent = world.client.post(f"/api/v1/schedule-proposals/{outstanding['id']}/confirm", headers=_auth(credential))
    assert by_agent.status_code in (403, 404)
    assert agent_schedules_repo().get("s-morning")["enabled"] is True

    stranger = _live_turn(world, email=GRANTEE, user_id="grantee1")
    refused_list = world.client.get(LIST, headers=_auth(_chat_credential("grantee1", GRANTEE, stranger.id)))
    assert refused_list.status_code == 403 and refused_list.json()["detail"]["code"] == "not_your_agent"
    off_web = _live_turn(world, surface="slack_dm")
    refused_web = world.client.get(LIST, headers=_auth(_chat_credential("owner1", OWNER, off_web.id)))
    assert refused_web.status_code == 403 and refused_web.json()["detail"]["code"] == "human_turn_required"

    agent_pauses_repo().pause(world.agent_id, "owner1")
    assert _post_proposal(world, credential, action="delete", schedule_id="s-morning").status_code == 401
    assert world.client.get(LIST, headers=_auth(credential)).status_code == 401


def test_a_stale_superseded_or_repeated_proposal_never_applies_over_a_newer_state(world):
    from src.repositories import agent_schedules_repo

    schedules = agent_schedules_repo()
    _seed_schedule(world, name="Weekly digest")
    credential = _chat_credential("owner1", OWNER, _live_turn(world).id)

    first = _post_proposal(world, credential, action="update", schedule_id="s-morning", prompt="Version A").json()
    second = _post_proposal(world, credential, action="update", schedule_id="s-morning", prompt="Version B").json()
    retry = _post_proposal(world, credential, action="update", schedule_id="s-morning", prompt="Version B").json()
    assert retry["id"] == second["id"]
    detail = world.client.get(f"/api/v1/schedule-proposals/{first['id']}", headers=_auth(world.owner)).json()
    assert detail["status"] == "superseded"
    gone = _confirm(world, first["id"])
    assert gone.status_code == 409 and gone.json()["detail"]["code"] == "proposal_superseded"

    edited = world.client.patch(
        "/api/v1/agents/biller/schedules/s-morning", json={"prompt": "Edited by hand"}, headers=_auth(world.owner)
    )
    assert edited.status_code == 200
    stale = world.client.get(f"/api/v1/schedule-proposals/{second['id']}", headers=_auth(world.owner)).json()
    assert stale["stale"] is True and stale["next_runs"] == []
    refused = _confirm(world, second["id"])
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "schedule_changed"
    assert schedules.get("s-morning")["prompt"] == "Edited by hand"

    fresh = _post_proposal(world, credential, action="update", schedule_id="s-morning", prompt="Version B").json()
    assert fresh["id"] != second["id"] and fresh["stale"] is False

    third = _post_proposal(world, credential, action="update", schedule_id="s-morning", prompt="Version C").json()
    once = _confirm(world, third["id"])
    twice = _confirm(world, third["id"])
    assert once.json()["applied"] is True and twice.json()["applied"] is False
    assert schedules.get("s-morning")["config_revision"] == 3 and schedules.get("s-morning")["prompt"] == "Version C"

    clash = _post_proposal(world, credential, action="create", name="Weekly digest", schedule="daily 10:00", prompt="p")
    assert clash.status_code == 409
    detail = clash.json()["detail"]
    assert detail["code"] == "schedule_name_exists" and detail["existing"]["schedule_id"] == "s-morning"
    assert len(schedules.list_for_agent(world.agent_id)) == 1

    ghost = _post_proposal(world, credential, action="delete", schedule_id="s-morning").json()
    schedules.delete("s-morning")
    gone_target = _confirm(world, ghost["id"])
    assert gone_target.status_code == 409 and gone_target.json()["detail"]["code"] == "schedule_changed"


def test_a_sweep_does_not_claim_a_paused_or_edited_schedule(world):
    from datetime import UTC, datetime

    from src.repositories import agent_schedules_repo

    schedules = agent_schedules_repo()
    _seed_schedule(world)
    loaded = schedules.get("s-morning")
    now = datetime.now(UTC)
    paused = world.client.patch(
        "/api/v1/agents/biller/schedules/s-morning", json={"enabled": False}, headers=_auth(world.owner)
    )
    assert paused.status_code == 200
    assert schedules.claim_for_run("s-morning", loaded["last_run_at"], now, loaded["config_revision"]) is False

    resumed = world.client.patch(
        "/api/v1/agents/biller/schedules/s-morning", json={"enabled": True}, headers=_auth(world.owner)
    )
    assert resumed.status_code == 200
    current = schedules.get("s-morning")
    assert current["config_revision"] == loaded["config_revision"] + 2
    assert schedules.claim_for_run("s-morning", current["last_run_at"], now, loaded["config_revision"]) is False
    assert schedules.claim_for_run("s-morning", current["last_run_at"], now, current["config_revision"]) is True


def test_the_owners_own_turn_applies_at_once_and_only_their_browser_can_undo_it(world):
    from src.repositories import agent_schedules_repo

    schedules = agent_schedules_repo()
    _level("except_critical")
    session = _live_turn(world)
    credential = _chat_credential("owner1", OWNER, session.id)
    created = _propose(world, session, timezone="Europe/Prague")
    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "applied" and body["applied_in_turn"] is True and body["undoable"] is True
    assert body["confirm_url"] is None and len(body["next_runs"]) == 3
    assert schedules.get(body["schedule_id"])["prompt"] == TERMS["prompt"]

    assert _undo(world, body["id"], credential).status_code in (403, 404)
    assert schedules.get(body["schedule_id"]) is not None
    undone = _undo(world, body["id"])
    assert undone.status_code == 200 and undone.json()["undone"] is True
    assert undone.json()["proposal"]["status"] == "undone" and undone.json()["proposal"]["undoable"] is False
    assert schedules.get(body["schedule_id"]) is None
    again = _undo(world, body["id"])
    assert again.status_code == 200 and again.json()["undone"] is False

    _seed_schedule(world)
    changed = _post_proposal(world, credential, action="update", schedule_id="s-morning", schedule="daily 08:16")
    assert changed.json()["status"] == "applied"
    assert schedules.get("s-morning")["schedule"] == "daily 08:16"
    assert _undo(world, changed.json()["id"]).status_code == 200
    restored = schedules.get("s-morning")
    assert restored["schedule"] == "daily 09:00" and restored["timezone"] == "Europe/Prague"

    later = _post_proposal(world, credential, action="update", schedule_id="s-morning", prompt="New prompt.").json()
    edited = world.client.patch(
        "/api/v1/agents/biller/schedules/s-morning", json={"prompt": "Edited by hand"}, headers=_auth(world.owner)
    )
    assert edited.status_code == 200
    assert (
        world.client.get(f"/api/v1/schedule-proposals/{later['id']}", headers=_auth(world.owner)).json()["undoable"]
        is False
    )
    stale = _undo(world, later["id"])
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "schedule_changed"
    assert schedules.get("s-morning")["prompt"] == "Edited by hand"

    deleted = _post_proposal(world, credential, action="delete", schedule_id="s-morning").json()
    assert deleted["status"] == "applied" and schedules.get("s-morning") is None
    back = _undo(world, deleted["id"]).json()
    assert back["schedule"]["id"] != "s-morning" and back["schedule"]["prompt"] == "Edited by hand"
    assert [row["name"] for row in schedules.list_for_agent(world.agent_id)] == ["Morning report"]

    _level("ask")
    waiting = _post_proposal(world, credential, action="pause", schedule_id=back["schedule"]["id"]).json()
    assert waiting["status"] == "pending" and waiting["undoable"] is False
    assert schedules.get(back["schedule"]["id"])["enabled"] is True
    refused = _undo(world, waiting["id"])
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "proposal_not_undoable"


def test_a_default_agents_routine_applied_in_its_chat_reports_there(world, monkeypatch):
    from app.chat import copilot_background_runs
    from src.repositories import agent_schedules_repo, agents_repo

    world.agent_id = agents_repo().get_or_create_default("owner1")["id"]
    monkeypatch.setattr(copilot_background_runs, "enabled", lambda config=None: True)
    _level("everything")
    session = _live_turn(world)
    body = _propose(world, session).json()
    assert body["status"] == "applied"
    assert agent_schedules_repo().get(body["schedule_id"])["home_session_id"] == session.id

    agent_schedules_repo().update(body["schedule_id"], timezone=None)
    other = _live_turn(world)
    moved = _post_proposal(
        world,
        _chat_credential("owner1", OWNER, other.id),
        action="update",
        schedule_id=body["schedule_id"],
        prompt="Changed elsewhere.",
    ).json()
    assert agent_schedules_repo().get(body["schedule_id"])["home_session_id"] == other.id
    assert _undo(world, moved["id"]).status_code == 200
    restored = agent_schedules_repo().get(body["schedule_id"])
    assert restored["home_session_id"] == session.id and restored["timezone"] is None


def test_a_schedule_is_saved_only_with_its_tools_approved_for_runs_nobody_watches(world, monkeypatch):
    from app.chat.schedule_tools import ScheduleTools
    from src.repositories import agent_schedules_repo, agent_tool_approvals_repo

    approvals = agent_tool_approvals_repo()
    approvals.replace(world.agent_id, ["tool:mail.read"], actor_id="owner1")
    needs: dict[str, ScheduleTools] = {}

    def checked(agent, owner_id, names, apps=None):
        found = needs[",".join(names)]
        return ScheduleTools(names=list(names), grants=found.grants, blockers=found.blockers)

    def grant(key, mutating=False, standing=False):
        return {"key": key, "name": key.split(".")[-1], "source": "Mail", "mutating": mutating, "standing": standing}

    monkeypatch.setattr("app.api.agent_schedule_proposals.check_schedule_tools", checked)
    needs["mail.read,mail.label"] = ScheduleTools(grants=[grant("tool:mail.read"), grant("tool:mail.label", True)])
    needs["mail.label"] = ScheduleTools(grants=[grant("tool:mail.label", True, standing=True)])
    needs["mail.send"] = ScheduleTools(
        blockers=[{"name": "mail.send", "source": "Mail", "code": "always_asks", "message": "m", "remedy": "r"}]
    )
    needs["slack.read"] = ScheduleTools(grants=[grant("tool:slack.read")])
    _level("except_critical")
    session = _live_turn(world)
    credential = _chat_credential("owner1", OWNER, session.id)

    missing = _post_proposal(world, credential, **{**TERMS, "tools": None})
    assert missing.status_code == 400 and missing.json()["detail"]["code"] == "tools_required"
    blocked = _propose(world, session, tools=["mail.send"])
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "schedule_tools_blocked"
    assert blocked.json()["detail"]["tools"][0]["code"] == "always_asks"
    assert agent_schedules_repo().list_for_agent(world.agent_id) == []

    asked = _propose(world, session, tools=["mail.read", "mail.label"]).json()
    assert asked["status"] == "pending" and agent_schedules_repo().list_for_agent(world.agent_id) == []
    first = _confirm(world, asked["id"]).json()["proposal"]
    assert first["status"] == "applied" and first["tools_granted"] == ["tool:mail.label"]
    assert [t["key"] for t in first["tools"]] == ["tool:mail.read", "tool:mail.label"]
    assert approvals.list_keys(world.agent_id) == ["tool:mail.label", "tool:mail.read"]
    second = _propose(world, session, name="Evening labels", tools=["mail.label"]).json()
    assert second["status"] == "applied" and second["tools_granted"] == []
    third = _settled(world, _propose(world, session, name="Slack digest", tools=["slack.read"]))
    assert approvals.list_keys(world.agent_id) == ["tool:mail.label", "tool:mail.read", "tool:slack.read"]

    assert _undo(world, first["id"]).status_code == 200
    assert _undo(world, third["id"]).status_code == 200
    assert approvals.list_keys(world.agent_id) == ["tool:mail.label", "tool:mail.read", "tool:slack.read"]
    approvals.replace(world.agent_id, ["tool:mail.label", "tool:mail.read"], actor_id="owner1")

    _level("ask")
    pending = _propose(world, session, name="Later", tools=["slack.read"]).json()
    twin = _propose(world, session, name="Later twin", tools=["slack.read"]).json()
    assert pending["status"] == "pending" and pending["tools_granted"] == []
    assert "tool:slack.read" not in approvals.list_keys(world.agent_id)
    confirmed = _confirm(world, pending["id"]).json()["proposal"]
    assert confirmed["tools_granted"] == ["tool:slack.read"]
    assert "tool:slack.read" in approvals.list_keys(world.agent_id)
    needs["slack.read"] = ScheduleTools(grants=[grant("tool:slack.read", standing=True)])
    second_confirm = _confirm(world, twin["id"])
    assert second_confirm.status_code == 200
    assert second_confirm.json()["proposal"]["tools"][0]["standing"] is True

    _level("except_critical")
    needs["gone"] = ScheduleTools(grants=[grant("tool:revoked.read", standing=True)])
    vanished = _propose(world, session, name="Vanished", tools=["gone"])
    assert vanished.status_code == 409 and vanished.json()["detail"]["code"] == "schedule_tools_changed"
    assert agent_schedules_repo().get_by_name(world.agent_id, "Vanished") is None
    from src.repositories import agent_schedule_proposals_repo

    recent = agent_schedule_proposals_repo().list_recent(world.agent_id, "owner1", 50)
    assert all(row["name"] != "Vanished" for row in recent)
    _level("ask")

    needs["cal.read"] = ScheduleTools(grants=[grant("tool:cal.read")])
    stale = _propose(world, session, name="Calendar", tools=["cal.read"]).json()
    needs["cal.read"] = ScheduleTools(grants=[grant("tool:cal.read"), grant("tool:cal.write", True)])
    changed = _confirm(world, stale["id"])
    assert changed.status_code == 409 and changed.json()["detail"]["code"] == "schedule_tools_changed"
    assert "tool:cal.read" not in approvals.list_keys(world.agent_id)

    _level("except_critical")
    repaired = _settled(
        world,
        _post_proposal(world, credential, action="update", schedule_id=second["schedule_id"], tools=["cal.read"]),
    )
    assert repaired["status"] == "applied" and repaired["changed_fields"] == []
    assert {"tool:cal.read", "tool:cal.write"} <= set(approvals.list_keys(world.agent_id))
    unchanged = _post_proposal(world, credential, action="update", schedule_id=second["schedule_id"])
    assert unchanged.status_code == 409 and unchanged.json()["detail"]["code"] == "no_change"


def test_a_schedule_that_writes_to_an_app_settles_the_agents_write_consent_when_it_is_saved(world, monkeypatch):
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    from app.chat.schedule_tools import ScheduleTools, _check_apps, clean_apps
    from src.repositories import (
        agent_tool_approvals_repo,
        audit_repo,
        data_app_agent_access_repo,
        data_apps_repo,
    )

    world.flags["agent_data_app_access"] = True

    def checked(agent, owner_id, names, apps=None):
        result = ScheduleTools(names=list(names))
        result.grants.append(
            {"key": "agnes:data_app_table_append", "name": "data_app_table_append", "source": "Agnes", "mutating": True}
        )
        _check_apps(str(agent["id"]), owner_id, clean_apps(apps), result)
        return result

    monkeypatch.setattr("app.api.agent_schedule_proposals.check_schedule_tools", checked)
    sales = data_apps_repo().create(slug="sales", name="Sales", owner_user_id="owner1")
    data_apps_repo().record_deploy(sales, "sha1")
    foreign = data_apps_repo().create(slug="foreign", name="Foreign", owner_user_id="grantee1")
    data_apps_repo().record_deploy(foreign, "sha1")
    data_apps_repo().create(slug="undeployed", name="Undeployed", owner_user_id="owner1")
    access = data_app_agent_access_repo()
    tool = ["data_app_table_append"]
    session = _live_turn(world)

    missing = _propose(world, session, tools=tool)
    assert missing.status_code == 400 and missing.json()["detail"]["code"] == "apps_required"
    stray = _propose(world, session, tools=[], apps=["sales"])
    assert stray.status_code == 400 and stray.json()["detail"]["code"] == "apps_without_tool"
    _viewable_foreign_app()
    for slug, code in (
        ("foreign", "app_not_found"),
        ("shared", "app_not_editable"),
        ("nope", "app_not_found"),
        ("undeployed", "app_not_found"),
    ):
        blocked = _propose(world, session, tools=tool, apps=[slug])
        assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "schedule_tools_blocked"
        assert blocked.json()["detail"]["tools"][0]["code"] == code
    world.flags["agent_data_app_access"] = False
    off = _propose(world, session, tools=tool, apps=["sales"])
    assert off.json()["detail"]["tools"][0]["code"] == "app_switch_off"
    world.flags["agent_data_app_access"] = True
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "0")
    hosted_off = _propose(world, session, tools=tool, apps=["sales"])
    assert hosted_off.json()["detail"]["tools"][0]["code"] == "app_switch_off"
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    assert (access.get(sales) or {}).get("append_agent_ids") is None

    _level("except_critical")
    asked = _propose(world, session, tools=tool, apps=["sales"]).json()
    assert asked["status"] == "pending" and access.get(sales) is None
    first = _confirm(world, asked["id"]).json()["proposal"]
    assert first["status"] == "applied"
    assert f"app_append:{sales}" in first["tools_granted"]
    assert access.get(sales)["append_agent_ids"] == [world.agent_id]
    assert f"app_append:{sales}" not in agent_tool_approvals_repo().list_keys(world.agent_id)
    rows, _ = audit_repo().query(action="data_app.agent_access_set", resource="data_app:sales")
    assert rows[0]["params"]["via"] == "schedule_proposal" and rows[0]["params"]["proposal_id"] == first["id"]

    second = _propose(world, session, name="Evening", tools=tool, apps=["sales"]).json()
    assert f"app_append:{sales}" not in second["tools_granted"]
    assert next(t for t in second["tools"] if t["name"] == "sales")["standing"] is True
    assert _undo(world, first["id"]).status_code == 200
    assert access.get(sales)["append_agent_ids"] == [world.agent_id]

    _level("ask")
    access.set_access(
        sales, enabled=None, agent_ids=None, set_agents=False, updated_by="owner1", append_agent_ids=[], set_append=True
    )
    pending = _propose(world, session, name="Later", tools=tool, apps=["sales"]).json()
    assert pending["status"] == "pending" and access.get(sales)["append_agent_ids"] == []
    assert _confirm(world, pending["id"]).status_code == 200
    assert access.get(sales)["append_agent_ids"] == [world.agent_id]

    standing = _propose(world, session, name="Standing", tools=tool, apps=["sales"]).json()
    assert next(t for t in standing["tools"] if t["name"] == "sales")["standing"] is True
    access.set_access(
        sales, enabled=None, agent_ids=None, set_agents=False, updated_by="owner1", append_agent_ids=[], set_append=True
    )
    changed = _confirm(world, standing["id"])
    assert changed.status_code == 409 and changed.json()["detail"]["code"] == "schedule_tools_changed"
    assert access.get(sales)["append_agent_ids"] == []


def test_the_schedule_check_names_the_app_the_owner_and_the_agents_standing_write_consent(world, monkeypatch):
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    from app.chat.schedule_tools import check_schedule_tools
    from src.repositories import agents_repo, data_app_agent_access_repo, data_apps_repo

    world.flags["agent_data_app_access"] = True
    agent = agents_repo().get_by_id(world.agent_id)
    mine = data_apps_repo().create(slug="dk-mine", name="Mine", owner_user_id="owner1")
    data_apps_repo().record_deploy(mine, "sha1")
    theirs = data_apps_repo().create(slug="dk-theirs", name="Theirs", owner_user_id="grantee1")
    data_apps_repo().record_deploy(theirs, "sha1")
    data_apps_repo().create(slug="dk-draft", name="Never deployed", owner_user_id="owner1")
    names = ["data_app_table_append"]

    fresh = check_schedule_tools(agent, "owner1", names, ["dk-mine"])
    assert fresh.unchecked is False and fresh.blockers == [] and fresh.apps == ["dk-mine"]
    assert f"app_append:{mine}" in fresh.keys
    grant = next(g for g in fresh.grants if g["key"] == f"app_append:{mine}")
    assert grant == {"key": f"app_append:{mine}", "name": "dk-mine", "source": "Data app", "mutating": True}

    _viewable_foreign_app()
    blocked = check_schedule_tools(agent, "owner1", names, ["dk-theirs", "shared", "dk-draft", "dk-gone"])
    assert [(b["name"], b["code"]) for b in blocked.blockers] == [
        ("dk-theirs", "app_not_found"),
        ("shared", "app_not_editable"),
        ("dk-draft", "app_not_found"),
        ("dk-gone", "app_not_found"),
    ]

    data_app_agent_access_repo().set_access(
        mine,
        enabled=None,
        agent_ids=None,
        set_agents=False,
        updated_by="owner1",
        append_agent_ids=[world.agent_id],
        set_append=True,
    )
    standing = check_schedule_tools(agent, "owner1", names, ["dk-mine"])
    assert next(g for g in standing.grants if g["key"] == f"app_append:{mine}")["standing"] is True

    from src.repositories import agent_tool_approvals_repo

    publish = ["artifact_create_from_file", "artifact_update_from_file"]
    fresh_tools = check_schedule_tools(agent, "owner1", publish)
    assert fresh_tools.blockers == []
    assert fresh_tools.keys == ["agnes:artifact_create_from_file", "agnes:artifact_update_from_file"]
    assert not any(g.get("standing") for g in fresh_tools.grants)
    agent_tool_approvals_repo().replace(world.agent_id, ["agnes:artifact_create_from_file"], actor_id="owner1")
    held = check_schedule_tools(agent, "owner1", publish)
    assert {g["name"]: bool(g.get("standing")) for g in held.grants} == {
        "artifact_create_from_file": True,
        "artifact_update_from_file": False,
    }


def test_a_schedule_gets_every_read_of_the_connections_it_uses_but_writes_only_by_name(world, monkeypatch):
    from app.chat.schedule_tools import check_schedule_tools
    from src.agent_tool_preflight import ToolRowOut, ToolsetOut
    from src.repositories import agents_repo

    def row(tool_id, name, source, mutating=False):
        return ToolRowOut(
            tool_id=tool_id,
            name=name,
            source_id=source.lower(),
            source_name=source,
            mutating=mutating,
            status="limited",
            code="approval_required",
        )

    tools = [
        row("l1", "list_issues", "Linear"),
        row("l2", "whoami", "Linear"),
        row("l3", "create_issue", "Linear", mutating=True),
        row("g1", "search_threads", "Gmail"),
    ]
    toolset = ToolsetOut(engine="docker", surface="api", checked_at="now", check="ok", tools=tools)
    monkeypatch.setattr("src.agent_tool_preflight.resolve_agent_toolset", lambda *a, **k: toolset)
    agent = agents_repo().get_by_id(world.agent_id)

    checked = check_schedule_tools(agent, "owner1", ["Linear.list_issues"])
    assert checked.blockers == [] and checked.keys == ["tool:l1", "tool:l2"]
    assert [bool(g.get("implied")) for g in checked.grants] == [False, True]
    writes = check_schedule_tools(agent, "owner1", ["Linear.create_issue"])
    assert writes.keys == ["tool:l1", "tool:l2", "tool:l3"]
    for name in ("Linear_create_issue", "mcp__agnes__Linear_create_issue"):
        assert check_schedule_tools(agent, "owner1", [name]).keys == ["tool:l1", "tool:l2", "tool:l3"]
    assert check_schedule_tools(agent, "owner1", ["mcp__agnes-foundation__Linear_create_issue"]).keys == []


def test_a_run_nobody_watches_is_not_offered_tools_it_could_only_have_refused(world):
    from app.chat.tool_approvals import unattended_refused_tool_ids
    from app.chat.types import Surface
    from src.repositories import agent_tool_approvals_repo, chat_session_repo

    def entry(tool_id, source_id, name):
        return SimpleNamespace(tool_id=tool_id, source_id=source_id, source_name=source_id.title(), exposed_name=name)

    entries = [entry("l1", "linear", "list_issues"), entry("l2", "linear", "whoami"), entry("g1", "gmail", "search")]
    run = chat_session_repo().create_session(user_email=OWNER, surface=Surface.API, agent_id=world.agent_id)
    chat = chat_session_repo().create_session(user_email=OWNER, surface=Surface.WEB, agent_id=world.agent_id)
    agent_tool_approvals_repo().replace(world.agent_id, ["tool:l1", "source:gmail"], actor_id="owner1")

    assert unattended_refused_tool_ids(entries, world.agent_id, run.id) == {"l2"}
    assert unattended_refused_tool_ids(entries, world.agent_id, chat.id) == frozenset()
    world.flags["approval_level_limit"] = "everything"
    _level("everything")
    assert unattended_refused_tool_ids(entries, world.agent_id, run.id) == frozenset()


def test_the_agent_tells_its_owner_in_chat_how_its_scheduled_run_went(world):
    from app.auth.access import mint_agent_session_jwt
    from app.chat.types import Surface
    from src.repositories import agent_runs_repo, agents_repo, chat_session_repo

    _seed_schedule(world)
    run_session = chat_session_repo().create_session(user_email=OWNER, surface=Surface("api"), agent_id=world.agent_id)
    runs = agent_runs_repo()
    runs.open_run(
        "run_morning",
        world.agent_id,
        "owner1",
        "schedule",
        "Report on yesterday.",
        status="running",
        trigger_ref="s-morning",
        session_id=run_session.id,
    )
    runs.close_run(
        "run_morning", "succeeded", summary="No report today.", report_kind="problem", headline="Gmail asked first."
    )
    in_chat = _auth(mint_agent_session_jwt(_live_turn(world).id))

    last = world.client.get(LIST, headers=in_chat).json()["schedules"][0]["last_run"]
    assert last["run_id"] == "run_morning" and last["status"] == "succeeded"
    assert last["report_kind"] == "problem" and last["headline"] == "Gmail asked first."

    listed = world.client.get(f"/api/v1/agents/{world.agent_id}/runs", headers=in_chat)
    assert listed.status_code == 200
    (row,) = listed.json()["data"]
    assert row["id"] == "run_morning" and row["content_withheld"] is False and row["can_cancel"] is False
    detail = world.client.get(f"/api/v1/agents/{world.agent_id}/runs/run_morning", headers=in_chat)
    assert detail.status_code == 200 and detail.json()["prompt"] == "Report on yesterday."
    transcript = world.client.get(f"/api/v1/agents/{world.agent_id}/runs/run_morning/transcript", headers=in_chat)
    assert transcript.status_code == 200 and transcript.json()["run_id"] == "run_morning"

    other_id = str(uuid.uuid4())
    agents_repo().create(id=other_id, owner_user_id="owner1", name="Other", slug="other", status="ready")
    unattended = _auth(mint_agent_session_jwt(run_session.id))
    idle = _auth(
        mint_agent_session_jwt(
            chat_session_repo().create_session(user_email=OWNER, surface=Surface("web"), agent_id=world.agent_id).id
        )
    )
    for headers, path in (
        (in_chat, f"/api/v1/agents/{other_id}/runs"),
        (unattended, f"/api/v1/agents/{world.agent_id}/runs"),
        (idle, f"/api/v1/agents/{world.agent_id}/runs/run_morning"),
        (unattended, f"/api/v1/agents/{world.agent_id}/runs/run_morning/transcript"),
    ):
        refused = world.client.get(path, headers=headers)
        assert refused.status_code == 403, path
        assert refused.json()["detail"]["code"] == "agent_runtime_requires_owner_credential"
