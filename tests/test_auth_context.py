"""AuthContext — the one classifier of credential kind + feature flags."""

from app.auth_context import (
    CREDENTIAL_SESSION,
    CREDENTIAL_STACK_PAT,
    CREDENTIAL_USER_PAT,
    build_auth_context,
)


def test_session_cookie_user_is_classified_as_session():
    ctx = build_auth_context({"id": "u1", "email": "a@example.com"})
    assert ctx.credential == CREDENTIAL_SESSION
    assert ctx.account_id == "u1"


def test_stack_surface_pat_is_classified_as_stack_pat():
    user = {"id": "u1", "email": "a@example.com", "token_type": "pat", "credential_surface": "stack"}
    assert build_auth_context(user).credential == CREDENTIAL_STACK_PAT


def test_full_surface_pat_is_classified_as_user_pat():
    user = {"id": "u1", "email": "a@example.com", "token_type": "pat", "credential_surface": "all"}
    assert build_auth_context(user).credential == CREDENTIAL_USER_PAT


def test_features_carry_the_rail_gates():
    ctx = build_auth_context({"id": "u1", "email": "a@example.com"})
    assert set(ctx.features) == {"can_chat", "can_agent_profiles", "can_news", "password_auth", "data_apps"}
