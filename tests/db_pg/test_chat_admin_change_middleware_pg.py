from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from src.chat_admin_policy import CATEGORIES
from src.repositories import chat_admin_changes_repo
from tests.db_pg._chat_admin_change_world import admin_change_world  # noqa: F401

pytestmark = pytest.mark.pg_only

HOLD_PATH = "/api/admin/memory-domains"
HOLD_BODY = {"name": "Churn", "slug": "churn"}


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _audit(action: str) -> list[dict]:
    import json

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action=action, limit=50)
    out = []
    for row in rows:
        params = row["params"]
        out.append({**row, "params": json.loads(params) if isinstance(params, str) else (params or {})})
    return out


def _allow_everything(world) -> None:
    for category in CATEGORIES:
        world.set_policy(category, "allow")


def _hold(world):
    return world.client.post(HOLD_PATH, headers=world.chat_headers(), json=HOLD_BODY)


def _approved(world) -> tuple[str, str]:
    world.set_policy("knowledge", "ask")
    held = _hold(world)
    assert held.status_code == 202, held.text
    change_id = held.json()["request_id"]
    jti = uuid.uuid4().hex
    assert chat_admin_changes_repo().approve(change_id, by_user_id="admin1", execution_jti=jti, now=datetime.now(UTC))
    return change_id, jti


def _replay_token(world, change_id: str, jti: str) -> str:
    from app.auth.jwt import create_access_token

    return create_access_token(
        "admin1",
        "admin@test.com",
        expires_delta=timedelta(seconds=60),
        token_id=jti,
        extra_claims={"scope": "chat", "chat_session_id": world.session_id, "admin_change": change_id},
    )


def test_allow_runs_at_once_and_leaves_a_trace(admin_change_world):
    w = admin_change_world
    created = w.client.post(
        "/api/broker/agnes-api",
        headers=w.ticket_headers(),
        json={"method": "POST", "path": HOLD_PATH, "body": HOLD_BODY},
    )
    assert created.status_code == 201, created.text
    row = chat_admin_changes_repo().list_for_session(w.session_id, "admin1")[0]
    assert (row["policy"], row["category"], row["state"], row["initiator"]) == (
        "allow",
        "knowledge",
        "executed",
        "command",
    )
    assert _audit("chat.admin_change.run")[-1]["params"]["policy"] == "allow"


def test_a_tool_call_is_attributed_to_the_tool(admin_change_world):
    w = admin_change_world
    response = w.client.post(
        HOLD_PATH, headers={**w.foundation_headers(), "X-Agnes-Tool": "admin_memory_domains_create"}, json=HOLD_BODY
    )
    assert response.status_code == 201, response.text
    row = chat_admin_changes_repo().list_for_session(w.session_id, "admin1")[0]
    assert (row["initiator"], row["tool_name"]) == ("tool", "admin_memory_domains_create")


def test_a_configured_deny_refuses_and_flips_back_live(admin_change_world):
    admin_change_world.set_policy("knowledge", "deny")
    refused = _hold(admin_change_world)
    assert refused.status_code == 403 and "does not let a chat make" in refused.text
    admin_change_world.set_policy("knowledge", "allow")
    assert _hold(admin_change_world).status_code == 201


def _fixed_attempt(world, attempt: str):
    headers = world.chat_headers()
    if attempt == "pat_mint":
        return world.client.post("/auth/tokens", headers=headers, json={"name": "x"})
    if attempt == "human_credential_route":
        return world.client.put("/api/admin/wallet/key", headers=headers, json={"private_key": "0x" + "1" * 64})
    if attempt == "policy_patch":
        return _save_config(world, {"chat_admin_policy": {"knowledge": "allow"}})
    if attempt == "trust_patch":
        return _save_config(world, {"chat_admin_trust": {"trusted_web_prefixes": ["https://example.com"]}})
    return world.client.post("/admin/chat/c1/tail-ticket", headers=headers)


def _save_config(world, sections: dict):
    return world.client.post("/api/admin/server-config", headers=world.chat_headers(), json={"sections": sections})


@pytest.mark.parametrize(
    "attempt", ["pat_mint", "human_credential_route", "policy_patch", "trust_patch", "transcript_route_mode_on"]
)
def test_the_fixed_core_holds_with_every_category_allowed(admin_change_world, attempt, monkeypatch):
    from app.auth import admin_routes

    if attempt == "transcript_route_mode_on":
        monkeypatch.setattr(admin_routes, "super_admin_mode", lambda: True)
    _allow_everything(admin_change_world)
    response = _fixed_attempt(admin_change_world, attempt)
    assert response.status_code in (401, 403)
    assert not chat_admin_changes_repo().list_for_session(admin_change_world.session_id, "admin1")


@pytest.mark.parametrize("kind", ["brain-fast-path", "session-sensitivity-rate"])
def test_a_job_a_chat_may_never_queue_is_refused_with_every_category_allowed(admin_change_world, kind):
    _allow_everything(admin_change_world)
    response = admin_change_world.client.post(
        "/api/jobs", headers=admin_change_world.chat_headers(), json={"kind": kind, "payload": {}}
    )
    assert response.status_code == 403 and "admin_change_fixed" in response.text
    assert not chat_admin_changes_repo().list_for_session(admin_change_world.session_id, "admin1")


def test_a_config_patch_touching_a_protected_key_is_refused_whole(admin_change_world):
    from app.instance_config import get_value

    _allow_everything(admin_change_world)
    refused = _save_config(admin_change_world, {"features": {"chat_admin_writes": False, "news": True}})
    assert refused.status_code == 403 and "cannot be done from a chat" in refused.text
    assert get_value("features", "news") is not True


def test_a_grant_that_widens_the_chats_own_reach_asks(admin_change_world):
    from src.repositories import user_groups_repo

    w = admin_change_world
    w.set_policy("authority_graph", "allow")
    admin_group = next(g for g in user_groups_repo().list_all() if g["name"] == "Admin")
    body = {"group_id": admin_group["id"], "resource_type": "data_package", "resource_id": "x"}
    response = w.client.post("/api/admin/grants", headers=w.chat_headers(), json=body)
    assert response.status_code == 202, response.text


def _attempt(world, case: str):
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo

    headers = world.chat_headers()
    if case == "switch_off":
        world.overrides["chat_admin_writes"] = False
    elif case == "same_origin_on":
        world.overrides["data_apps_allow_same_origin"] = True
    elif case == "non_admin":
        session = chat_session_repo().create_session(user_email="analyst@test.com", surface=Surface.WEB)
        from tests.db_pg._chat_admin_change_world import _session_jwt

        token = _session_jwt(
            "analyst1", "analyst@test.com", scope="chat", chat_session_id=session.id, admin_gate_closed=True
        )
        headers = _bearer(token)
    elif case == "scoped_agent":
        agent_id = uuid.uuid4().hex
        agents_repo().create(
            id=agent_id, owner_user_id="admin1", name="Scoped", slug=f"scoped-{agent_id[:8]}", tables_mode="selected"
        )
        session = chat_session_repo().create_session(
            user_email="admin@test.com", surface=Surface.WEB, agent_id=agent_id
        )
        from tests.db_pg._chat_admin_change_world import _session_jwt

        token = _session_jwt(
            "admin1", "admin@test.com", scope="chat", chat_session_id=session.id, admin_gate_closed=True
        )
        headers = _bearer(token)
    return world.client.post(HOLD_PATH, headers=headers, json=HOLD_BODY)


@pytest.mark.parametrize("case", ["switch_off", "same_origin_on", "non_admin", "scoped_agent"])
def test_not_eligible_keeps_todays_refusal_and_records_nothing(admin_change_world, case):
    assert _attempt(admin_change_world, case).status_code == 403
    assert chat_admin_changes_repo().count_pending(user_id="admin1") == 0
    assert not chat_admin_changes_repo().list_for_session(admin_change_world.session_id, "admin1")


def test_an_identical_ask_while_pending_returns_the_same_card(admin_change_world):
    admin_change_world.set_policy("knowledge", "ask")
    first = _hold(admin_change_world)
    again = _hold(admin_change_world)
    assert first.status_code == 202 and again.json()["request_id"] == first.json()["request_id"]
    assert first.json()["status"] == "admin_change_pending"
    assert first.headers["X-Agnes-Admin-Change"] == first.json()["request_id"]


def test_the_replay_credential_runs_once_and_only_its_own_bytes(admin_change_world):
    w = admin_change_world
    change_id, jti = _approved(w)
    token = _replay_token(w, change_id, jti)
    assert w.client.post(HOLD_PATH, headers=_bearer(token), json={**HOLD_BODY, "slug": "other"}).status_code == 401
    assert w.client.post(HOLD_PATH, headers=_bearer(token), json=HOLD_BODY).status_code == 201
    assert w.client.post(HOLD_PATH, headers=_bearer(token), json=HOLD_BODY).status_code == 401
