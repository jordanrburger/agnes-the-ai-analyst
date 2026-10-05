"""Owner-only agent-autonomy settings refuse sandbox-derived tokens.

The broker replays a passthrough agent's requests under a plain owner JWT
that carries ``chat_session_id``. ``require_session_token`` accepts it, so
without ``app.auth.human_witnessed.deny_non_human`` an agent could grant
itself unattended tool approvals, raise its own execution ceilings, or arm
its own inbound trigger. Every route here must answer ``403
not_available_to_agent_session`` to such a token and keep working for the
owner's real session.
"""

from __future__ import annotations

import pytest

from tests.db_pg.test_agent_credentials_api import _auth, _create_agent, pg, vault_key  # noqa: F401

pytestmark = pytest.mark.usefixtures("vault_key")


def _chat_token() -> str:
    from app.auth.jwt import create_access_token

    return create_access_token(
        "owner1", "owner@test.com", extra_claims={"scope": "chat", "chat_session_id": "cs_anything"}
    )


def _slug(client, token, agent_id) -> str:
    return client.get(f"/api/v1/agents/{agent_id}", headers=_auth(token)).json()["slug"]


def _assert_refused(resp) -> None:
    # 403 either way: some read dependencies already refuse a chat-scoped
    # token before the handler runs (a plain-string detail); the handler's
    # own guard answers with the typed code.
    assert resp.status_code == 403, resp.text
    detail = resp.json()["detail"]
    if isinstance(detail, dict):
        assert detail["code"] == "not_available_to_agent_session"


def test_tool_approvals_refuse_a_sandbox_token(pg):  # noqa: F811
    c = pg["client"]
    agent_id = _create_agent(c, pg["owner"])
    chat = _chat_token()
    _assert_refused(c.get(f"/api/v1/agents/{agent_id}/tool-approvals", headers=_auth(chat)))
    _assert_refused(c.put(f"/api/v1/agents/{agent_id}/tool-approvals", json={"approvals": []}, headers=_auth(chat)))
    assert c.get(f"/api/v1/agents/{agent_id}/tool-approvals", headers=_auth(pg["owner"])).status_code == 200


def test_execution_profile_refuses_a_sandbox_token(pg):  # noqa: F811
    c = pg["client"]
    agent_id = _create_agent(c, pg["owner"])
    chat = _chat_token()
    _assert_refused(c.get(f"/api/v1/agents/{agent_id}/execution-profile", headers=_auth(chat)))
    _assert_refused(c.put(f"/api/v1/agents/{agent_id}/execution-profile", json={"max_turns": 5}, headers=_auth(chat)))
    assert c.get(f"/api/v1/agents/{agent_id}/execution-profile", headers=_auth(pg["owner"])).status_code == 200


def test_triggers_refuse_a_sandbox_token(pg):  # noqa: F811
    c = pg["client"]
    agent_id = _create_agent(c, pg["owner"])
    slug = _slug(c, pg["owner"], agent_id)
    chat = _chat_token()
    body = {"name": "hook", "verifier": "agnes", "prompt_template": "Run {{ event }}"}
    _assert_refused(c.get(f"/api/v1/agents/{slug}/triggers", headers=_auth(chat)))
    _assert_refused(c.post(f"/api/v1/agents/{slug}/triggers", json=body, headers=_auth(chat)))

    created = c.post(f"/api/v1/agents/{slug}/triggers", json=body, headers=_auth(pg["owner"]))
    assert created.status_code == 201, created.text
    tid = created.json()["id"]
    base = f"/api/v1/agents/{slug}/triggers/{tid}"
    _assert_refused(c.patch(base, json={"enabled": False}, headers=_auth(chat)))
    _assert_refused(c.post(f"{base}/rotate-secret", headers=_auth(chat)))
    _assert_refused(c.get(f"{base}/deliveries", headers=_auth(chat)))
    _assert_refused(c.delete(base, headers=_auth(chat)))
    assert c.delete(base, headers=_auth(pg["owner"])).status_code == 204
