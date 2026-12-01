from __future__ import annotations

from types import SimpleNamespace

import pytest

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
    session = chat_session_repo().create_session(
        user_email=BRAIN_SCORE_RUNNER_USER_EMAIL,
        surface=Surface.API,
        origin="brain_score",
        acting_user_id=PERSONA,
        brain_score_run_id="run1",
        brain_score_attempt_id="att1",
        initiator_user_id=INITIATOR,
    )
    return SimpleNamespace(client=seeded_app_both["client"], runner=runner, session_id=session.id)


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
