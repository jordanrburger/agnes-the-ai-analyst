from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

ADMIN_ID = "admin1"
ADMIN_EMAIL = "admin@test.com"
BROWSER_ORIGIN = "http://testserver"


def _session_jwt(user_id: str, email: str, **claims) -> str:
    from app.auth.jwt import create_access_token

    return create_access_token(user_id, email, typ="session", extra_claims=claims or None)


@pytest.fixture
def admin_change_world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Admin changes are Postgres-only")
    from cryptography.fernet import Fernet

    from app import switches
    from app.chat.types import Surface
    from app.instance_config import reset_cache
    from src.repositories import agents_repo, chat_outside_content_repo, chat_session_repo, ticket_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    overrides: dict[str, object] = {
        "chat_broker_admin_reads": True,
        "chat_admin_outside_content": True,
    }
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: overrides[name] if name in overrides else real(name))
    from app.chat import admin_changes

    monkeypatch.setattr(admin_changes, "parks_on_card", lambda session_id: False)
    reset_cache()
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    for uid in (ADMIN_ID, "analyst1"):
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")

    session = chat_session_repo().create_session(user_email=ADMIN_EMAIL, surface=Surface.WEB)
    agent_id = uuid.uuid4().hex
    agents_repo().create(
        id=agent_id,
        owner_user_id=ADMIN_ID,
        name="Transfer Agent",
        slug=f"transfer-{agent_id[:8]}",
        model="claude-opus-4-7",
    )

    def chat_headers() -> dict:
        token = _session_jwt(ADMIN_ID, ADMIN_EMAIL, scope="chat", chat_session_id=session.id, admin_gate_closed=True)
        return {"Authorization": f"Bearer {token}"}

    def ticket_headers(scope: str = "main") -> dict:
        return {"Authorization": f"Bearer {ticket_repo().mint(session.id, scope, ttl_seconds=60)}"}

    def foundation_headers() -> dict:
        from app.api import sandbox_foundation as foundation

        token = foundation._mint_mcp_access_token(session.id, native_sandbox=True)
        return {"Authorization": f"Bearer {token}"}

    def browser_headers(user: str = ADMIN_ID) -> dict:
        email = ADMIN_EMAIL if user == ADMIN_ID else f"{user}@test.com"
        return {"Authorization": f"Bearer {_session_jwt(user, email)}", "Origin": BROWSER_ORIGIN}

    def set_policy(category: str, value: str) -> None:
        overrides[f"chat_admin_policy_{category}"] = value

    def taint(kind: str, label: str) -> None:
        chat_outside_content_repo().mark(
            session_id=session.id, source_kind=kind, source_label=label, turn_id=None, now=datetime.now(UTC)
        )

    def record_value(kind: str, raw: str) -> None:
        from app.chat.outside_values import Value, value_hash

        chat_outside_content_repo().add_values(
            session.id, [(value_hash(Value(kind, raw)), kind, "web", "example.com")], datetime.now(UTC)
        )

    yield SimpleNamespace(
        client=seeded_app_both["client"],
        session_id=session.id,
        agent_id=agent_id,
        overrides=overrides,
        chat_headers=chat_headers,
        ticket_headers=ticket_headers,
        foundation_headers=foundation_headers,
        browser_headers=browser_headers,
        set_policy=set_policy,
        taint=taint,
        record_value=record_value,
    )
    reset_cache()


def held_request(world, *, method: str, path: str, body) -> tuple[str, str]:
    from src.repositories import chat_admin_changes_repo

    response = world.client.request(method, path, headers=world.chat_headers(), json=body)
    assert response.status_code == 202, response.text
    change_id = response.json()["request_id"]
    return change_id, chat_admin_changes_repo().get(change_id)["request_digest"]


def decide_as(world, change_id: str, decision: str, digest: str, headers: dict | None = None):
    return world.client.post(
        f"/api/chat/admin-changes/{change_id}/decision",
        headers=headers if headers is not None else world.browser_headers(),
        json={"decision": decision, "digest": digest},
    )


def age_request(change_id: str, seconds: int) -> None:
    from src.db_pg import get_engine

    shift = timedelta(seconds=seconds)
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE chat_admin_changes SET created_at = created_at - :s, "
                "expires_at = expires_at - :s, decided_at = decided_at - :s WHERE id = :id"
            ),
            {"s": shift, "id": change_id},
        )
