from __future__ import annotations

import contextlib
import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.pg_only

OWNER = "owner@test.com"
GRANTEE = "grantee@test.com"
TERMS = {"name": "Morning warning", "schedule": "cron 0 9 * * 1-5", "prompt": "Warn me about open invoices."}
PROPOSALS = "/api/v1/agent-schedule-proposals"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _chat_credential(user_id: str, email: str, session_id: str) -> str:
    from app.auth.jwt import create_access_token

    return create_access_token(user_id, email, extra_claims={"scope": "mcp-oauth", "chat_session_id": session_id})


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("schedule proposals are Postgres-only")
    from app.auth.jwt import create_access_token
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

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
        agent_id=agent_id,
        owner=create_access_token("owner1", OWNER),
        grantee=create_access_token("grantee1", GRANTEE),
    )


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
    assert confirmed.status_code == 200 and confirmed.json()["created"] is True
    schedule = confirmed.json()["schedule"]
    assert schedule["timezone"] == "Europe/Prague" and schedule["schedule"] == TERMS["schedule"]

    again = world.client.post(f"{url}/confirm", headers=_auth(world.owner))
    assert again.status_code == 200 and again.json()["created"] is False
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
