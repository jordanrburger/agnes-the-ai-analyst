from __future__ import annotations

import pytest

LEVEL = "/api/me/preferences/approval-level"


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("approval levels are Postgres-only")
    from app import switches

    real = switches.switch_value
    flags = {"approval_levels": True, "agent_surface_parity": True, "approval_level_limit": "everything"}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    client = seeded_app_both["client"]
    session = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}

    def pat(surface: str) -> dict[str, str]:
        made = client.post(
            "/auth/tokens", headers=session, json={"name": f"cli-{surface}", "expires_in_days": 5, "surface": surface}
        )
        assert made.status_code in (200, 201), made.text
        return {"Authorization": f"Bearer {made.json()['token']}"}

    return client, flags, pat


def _connector() -> dict[str, str]:
    from tests.helpers.auth import mint_mcp_oauth_token

    return {"Authorization": f"Bearer {mint_mcp_oauth_token('analyst1', 'analyst@test.com')}"}


def _sandbox() -> dict[str, str]:
    from app.auth.jwt import create_access_token

    token = create_access_token(
        user_id="analyst1", email="analyst@test.com", extra_claims={"scope": "chat", "chat_session_id": "s1"}
    )
    return {"Authorization": f"Bearer {token}"}


def test_a_full_surface_personal_token_only_lowers_the_level_and_the_connector_reads_it(world, seeded_app_both):
    client, _flags, pat = world
    session = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    full = pat("all")

    raised = client.put(LEVEL, headers=full, json={"level": "everything"})
    assert raised.status_code == 403 and raised.json()["detail"]["code"] == "interactive_session_required"
    assert client.put(LEVEL, headers=session, json={"level": "everything"}).json()["level"] == "everything"
    assert client.put(LEVEL, headers=full, json={"level": "except_critical"}).json()["level"] == "except_critical"
    assert client.put(LEVEL, headers=full, json={"level": "except_critical"}).status_code == 200
    assert client.get(LEVEL, headers=_connector()).json()["level"] == "except_critical"
    assert client.get(LEVEL, headers=pat("stack")).json()["level"] == "except_critical"


def test_the_instance_limit_holds_a_stored_level_and_refuses_a_higher_one(world, seeded_app_both):
    client, flags, _pat = world
    session = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    assert client.put(LEVEL, headers=session, json={"level": "everything"}).status_code == 200
    flags["approval_level_limit"] = "except_critical"

    assert client.get(LEVEL, headers=session).json() == {
        "level": "everything",
        "limit": "except_critical",
        "effective": "except_critical",
    }
    refused = client.put(LEVEL, headers=session, json={"level": "everything"})
    assert refused.status_code == 400
    assert refused.json()["detail"]["error"] == "approval_level_above_instance_limit"
    flags["approval_level_limit"] = "everything"
    assert client.get(LEVEL, headers=session).json()["effective"] == "everything"


def test_no_stack_token_connector_or_agent_run_raises_the_level(world):
    client, _flags, pat = world

    for headers in (pat("stack"), _connector(), _sandbox()):
        assert client.put(LEVEL, headers=headers, json={"level": "everything"}).status_code == 403
    assert client.get(LEVEL, headers=_sandbox()).status_code == 403


def test_without_the_parity_switch_only_the_web_session_sets_the_level(world):
    client, flags, pat = world
    flags["agent_surface_parity"] = False

    assert client.put(LEVEL, headers=pat("all"), json={"level": "everything"}).status_code == 403
    assert client.get(LEVEL, headers=_connector()).status_code == 403


def test_a_service_account_s_full_surface_token_cannot_raise_a_level(world, seeded_app_both):
    client, _flags, _pat = world
    admin = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    account = client.post("/api/admin/service-accounts", headers=admin, json={"name": "Nightly", "slug": "nightly"})
    assert account.status_code == 201, account.text
    minted = client.post(
        f"/api/admin/service-accounts/{account.json()['id']}/tokens",
        headers=admin,
        json={"name": "svc", "expires_in_days": 5, "surface": "all"},
    )
    assert minted.status_code == 201, minted.text

    put = client.put(LEVEL, headers={"Authorization": f"Bearer {minted.json()['token']}"}, json={"level": "everything"})

    assert put.status_code == 403
    assert put.json()["detail"]["code"] == "person_credential_required"
