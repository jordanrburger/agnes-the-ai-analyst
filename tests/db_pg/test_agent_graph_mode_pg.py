from __future__ import annotations
from app.instance_config import with_brand

import pytest

from app.chat.types import Surface

pytestmark = pytest.mark.pg_only

GRAPH_SECTION = "## Knowledge graph — entity and relationship questions"


@pytest.fixture
def graph_on(state_backend, seeded_app_both, monkeypatch):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    return seeded_app_both


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create(app, **extra) -> dict:
    r = app["client"].post("/api/v1/agents", json={"name": "Graph", **extra}, headers=_auth(app["analyst_token"]))
    assert r.status_code == 201, r.text
    return r.json()


def _session(agent: dict):
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email="analyst@test.com", surface=Surface.WEB, agent_id=agent["id"])


def _search(app, token: str):
    return app["client"].post("/api/graph/search", json={"type": "person"}, headers=_auth(token))


def _workspace_prompt_for(session):
    from app.chat.agent_profile import graph_enabled_for
    from app.chat.workspace_prompt import render_sandbox_workspace_prompt
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(session.agent_id)
    return render_sandbox_workspace_prompt(
        session.user_email,
        has_cli=False,
        graph_enabled=agent is None or graph_enabled_for(agent),
    )


def test_graph_mode_none_withholds_graph_tools_and_prompt(graph_on):
    from app.auth.access import mint_agent_session_jwt, token_graph_disabled
    from app.chat.agent_profile import FACTS_ACCESS_RAILS, build_profile
    from src.repositories import agents_repo

    persona = agents_repo().get_by_id(_create(graph_on, system_prompt="You research.", graph_mode="none")["id"])
    assert with_brand(FACTS_ACCESS_RAILS) not in build_profile(persona, surface=Surface.WEB).claude_md  # type: ignore[union-attr]

    plain = _create(graph_on, graph_mode="none")
    plain_session = _session(plain)
    assert GRAPH_SECTION not in (_workspace_prompt_for(plain_session) or "")
    assert token_graph_disabled(mint_agent_session_jwt(plain_session.id))

    default = _create(graph_on)
    default_session = _session(default)
    assert GRAPH_SECTION in (_workspace_prompt_for(default_session) or "")
    assert not token_graph_disabled(mint_agent_session_jwt(default_session.id))


def test_graph_call_under_a_graph_none_agent_is_refused(graph_on):
    from app.auth.access import mint_agent_session_jwt
    from app.auth.jwt import create_access_token

    agent = _create(graph_on, graph_mode="none")
    session = _session(agent)

    scoped = _search(graph_on, mint_agent_session_jwt(session.id))
    assert scoped.status_code == 403, scoped.text
    assert scoped.json()["detail"]["error"] == "graph_disabled_for_agent"

    owner_token = create_access_token(
        "analyst1", "analyst@test.com", extra_claims={"scope": "chat", "chat_session_id": session.id}
    )
    passthrough = _search(graph_on, owner_token)
    assert passthrough.status_code == 403, passthrough.text
    assert passthrough.json()["detail"]["error"] == "graph_disabled_for_agent"

    legacy = graph_on["client"].post(
        "/api/facts/search", json={"type": "person"}, headers=_auth(mint_agent_session_jwt(session.id))
    )
    assert legacy.status_code == 403, legacy.text

    pat = graph_on["client"].post(
        f"/api/v1/agents/{agent['id']}/tokens", json={"name": "eval"}, headers=_auth(graph_on["analyst_token"])
    )
    assert pat.status_code in (200, 201), pat.text
    assert _search(graph_on, pat.json()["token"]).status_code in (401, 403)


def test_graph_mode_defaults_to_all_and_keeps_graph_access(graph_on):
    from app.auth.access import mint_agent_session_jwt

    agent = _create(graph_on)
    assert agent["graph_mode"] == "all"
    assert _search(graph_on, mint_agent_session_jwt(_session(agent).id)).status_code == 200

    bad = graph_on["client"].put(
        f"/api/v1/agents/{agent['id']}", json={"graph_mode": "some"}, headers=_auth(graph_on["analyst_token"])
    )
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "invalid_mode"
