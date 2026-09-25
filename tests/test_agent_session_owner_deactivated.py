"""An agent session runs on its OWNER's authority. When the owner has been
deactivated there is no authority to lend — yet the resolver's
`typ="agent_session"` branch checked only that the owner ROW existed, so a
leaver's shared agent kept answering colleagues with the leaver's reach. The
owner's own tokens already died at the `active` check; this makes the agent
session die the same way (TCRD-282).
"""

from __future__ import annotations

import uuid

from app.chat.types import Surface
from src.repositories import agents_repo, chat_session_repo, users_repo


def _make_user():
    tag = uuid.uuid4().hex[:8]
    user_id, email = f"owner_left_{tag}", f"owner_left_{tag}@test.com"
    users_repo().create(id=user_id, email=email, name="Owner Who Left")
    return user_id, email


def _make_agent(owner_user_id):
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id=owner_user_id, name="Left Behind", slug=f"left-{uuid.uuid4().hex[:8]}")
    return agent_id


def test_an_agent_session_dies_with_its_owners_account(e2e_env):
    from app.auth.access import mint_agent_session_jwt
    from app.auth.pat_resolver import resolve_token_to_user
    from app.auth.session_principal import AgentPrincipal

    owner_id, owner_email = _make_user()
    agent_id = _make_agent(owner_id)
    session = chat_session_repo().create_session(user_email=owner_email, surface=Surface.WEB, agent_id=agent_id)
    token = mint_agent_session_jwt(session.id)

    principal, reason = resolve_token_to_user(None, token)
    assert reason is None and isinstance(principal, AgentPrincipal)  # sanity: alive while the owner is

    users_repo().update(owner_id, active=False)

    principal, reason = resolve_token_to_user(None, token)
    assert principal is None
    assert reason == "agent_owner_deactivated"


def test_the_reason_has_a_human_detail():
    from app.auth.dependencies import auth_detail_for_reason

    assert auth_detail_for_reason("agent_owner_deactivated") == "Agent owner deactivated"
