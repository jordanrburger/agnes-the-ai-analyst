from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.auth.jwt import verify_token
from app.auth.scoring_identity import ScoringAuthorityLost, ScoringBinding, revalidate

pytestmark = pytest.mark.pg_only

INITIATOR = "admin1"
PERSONA = "analyst1"
SECOND_PERSONA = "viewer1"


def _admin_group_id() -> str:
    from src.repositories import user_groups_repo

    return next(g["id"] for g in user_groups_repo().list_all() if g["name"] == "Admin")


def remove_admin_membership(user_id: str) -> None:
    from src.repositories import user_group_members_repo

    user_group_members_repo().remove_member(user_id, _admin_group_id())


def restore_admin_membership(user_id: str) -> None:
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member(user_id, _admin_group_id(), source="system_seed")


@pytest.fixture
def scoring_world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Brain Score is Postgres-only")
    from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL, ensure_brain_score_runner_user
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, users_repo

    users_repo().create(id=SECOND_PERSONA, email="viewer@test.com", name="Viewer")
    runner = ensure_brain_score_runner_user()

    def bind(persona: str = PERSONA, attempt: str = "att1", agent_id: str | None = None) -> str:
        return (
            chat_session_repo()
            .create_session(
                user_email=BRAIN_SCORE_RUNNER_USER_EMAIL,
                surface=Surface.API,
                origin="brain_score",
                agent_id=agent_id,
                acting_user_id=persona,
                brain_score_run_id="run1",
                brain_score_attempt_id=attempt,
                initiator_user_id=INITIATOR,
            )
            .id
        )

    return SimpleNamespace(
        client=seeded_app_both["client"],
        runner=runner,
        session_id=bind(),
        bind_second_session=bind,
    )


def test_demoted_initiator_or_deactivated_persona_fails_revalidate(scoring_world):
    from src.repositories import users_repo
    from src.service_accounts import SYSTEM_IDENTITY_KIND

    assert scoring_world.runner["kind"] == SYSTEM_IDENTITY_KIND
    binding = ScoringBinding("run1", "att1", INITIATOR, PERSONA)
    revalidate(binding)
    remove_admin_membership(INITIATOR)
    with pytest.raises(ScoringAuthorityLost) as lost:
        revalidate(binding)
    assert lost.value.reason == "initiator_not_admin"
    restore_admin_membership(INITIATOR)
    users_repo().update(PERSONA, active=False)
    with pytest.raises(ScoringAuthorityLost) as lost:
        revalidate(binding)
    assert lost.value.reason == "persona_inactive"


def test_initiator_as_themselves_passes_under_a_closed_gate_and_a_system_persona_does_not(
    scoring_world, super_admin_on
):
    from app.auth.admin_gate import close_for_request, reset_for_request

    super_admin_on(["admin@test.com"])
    closed = close_for_request(INITIATOR)
    try:
        revalidate(ScoringBinding("run1", "att2", INITIATOR, INITIATOR))
    finally:
        reset_for_request(closed)
    with pytest.raises(ScoringAuthorityLost) as lost:
        revalidate(ScoringBinding("run1", "att3", INITIATOR, scoring_world.runner["id"]))
    assert lost.value.reason == "persona_missing"


def test_mint_is_persona_with_claim_and_closed_gate_and_mcp_cache_is_per_attempt(scoring_world):
    from app.api import broker, sandbox_foundation
    from src.repositories import chat_session_repo, oauth_clients_repo

    payload = verify_token(broker._mint_identity_jwt(scoring_world.session_id, admin_gate_closed=False))
    assert payload["sub"] == PERSONA and payload["scope"] == "chat"
    assert payload["admin_gate_closed"] is True
    assert payload["brain_score"] == {"run": "run1", "attempt": "att1", "initiator": INITIATOR}
    assert payload["exp"] - payload["iat"] <= 15 * 60
    first = sandbox_foundation._mint_mcp_access_token(scoring_world.session_id)
    assert verify_token(first)["brain_score"]["attempt"] == "att1"
    other = scoring_world.bind_second_session(persona=SECOND_PERSONA, attempt="att2")
    assert verify_token(sandbox_foundation._mint_mcp_access_token(other))["sub"] == SECOND_PERSONA
    assert sandbox_foundation._mint_mcp_access_token(scoring_world.session_id) == first
    sandbox_foundation.drop_mcp_token(scoring_world.session_id)
    assert oauth_clients_repo().get_access_token(first)["revoked_at"] is not None
    chat_session_repo().archive_session(scoring_world.session_id)
    with pytest.raises(HTTPException) as refused:
        broker._mint_identity_jwt(scoring_world.session_id)
    assert refused.value.status_code == 401 and refused.value.detail == "scoring_authority_lost"


def test_mint_refuses_a_non_passthrough_or_foreign_agent(scoring_world):
    from app.api import broker, sandbox_foundation
    from src.repositories import agents_repo

    agents_repo().create(id="narrowed", owner_user_id=PERSONA, name="Narrowed", slug="narrowed", tables_mode="selected")
    agents_repo().create(id="foreign", owner_user_id=INITIATOR, name="Foreign", slug="foreign")
    for agent_id in ("narrowed", "foreign"):
        session_id = scoring_world.bind_second_session(attempt=f"att-{agent_id}", agent_id=agent_id)
        for mint in (broker._mint_identity_jwt, sandbox_foundation._mint_mcp_access_token):
            with pytest.raises(HTTPException) as refused:
                mint(session_id)
            assert refused.value.status_code == 401 and refused.value.detail == "scoring_agent_not_passthrough"


def test_mint_refuses_a_runner_session_without_a_binding(scoring_world):
    from app.api import broker, sandbox_foundation
    from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    unbound = chat_session_repo().create_session(user_email=BRAIN_SCORE_RUNNER_USER_EMAIL, surface=Surface.API).id
    for mint in (broker._mint_identity_jwt, sandbox_foundation._mint_mcp_access_token):
        with pytest.raises(HTTPException) as refused:
            mint(unbound)
        assert refused.value.status_code == 401 and refused.value.detail == "scoring_authority_lost"
