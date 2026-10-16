"""AuthContext — the one classifier of credential kind + feature flags.

Every dict-shaped case below mirrors EXACTLY what the real resolver stamps
onto the user dict (cited per test), rather than an invented shape — the
review that dispatched this fix round found `classify_credential`'s own tests
passing only because they hand-built a shape the resolver never actually
produces. The `AgentPrincipal` case constructs the real dataclass directly
(no network/DB needed for that one).
"""

from app.auth.session_principal import AgentPrincipal
from app.auth_context import (
    CREDENTIAL_AGENT_PAT,
    CREDENTIAL_SESSION,
    CREDENTIAL_STACK_PAT,
    CREDENTIAL_USER_PAT,
    build_auth_context,
    classify_credential,
)


def test_session_cookie_user_is_classified_as_session():
    ctx = build_auth_context({"id": "u1", "email": "a@example.com"})
    assert ctx.credential == CREDENTIAL_SESSION
    assert ctx.account_id == "u1"


def test_stack_surface_pat_is_classified_as_stack_pat():
    # app/auth/pat_resolver.py:625 — a PAT row's own `surface` column.
    user = {"id": "u1", "email": "a@example.com", "token_type": "pat", "credential_surface": "stack"}
    assert build_auth_context(user).credential == CREDENTIAL_STACK_PAT


def test_full_surface_pat_is_classified_as_user_pat():
    # app/auth/pat_resolver.py:625, surface='all'.
    user = {"id": "u1", "email": "a@example.com", "token_type": "pat", "credential_surface": "all"}
    assert build_auth_context(user).credential == CREDENTIAL_USER_PAT


def test_mcp_oauth_principal_is_stack_pat_not_session():
    # app/auth/pat_resolver.py:494/502 — an MCP-OAuth connector token (Claude
    # Desktop / claude.ai) stamps `credential_surface="stack"` and
    # `token_type="mcp_oauth"` onto an otherwise session-shaped dict. It used
    # to fall through to CREDENTIAL_SESSION because the classifier only ever
    # looked for `token_type == "pat"`.
    user = {"id": "u1", "email": "a@example.com", "token_type": "mcp_oauth", "credential_surface": "stack"}
    assert classify_credential(user) == CREDENTIAL_STACK_PAT
    assert build_auth_context(user).credential == CREDENTIAL_STACK_PAT


def test_keboola_header_principal_is_stack_pat_not_session():
    # app/auth/keboola_header.py:267-268 — the X-StorageApi-Token header path
    # stamps the identical pair for the identical reason ("PAT-equivalent
    # narrowing").
    user = {"id": "u1", "email": "a@example.com", "token_type": "keboola_token", "credential_surface": "stack"}
    assert classify_credential(user) == CREDENTIAL_STACK_PAT
    assert build_auth_context(user).credential == CREDENTIAL_STACK_PAT


def test_agent_principal_is_agent_pat_and_never_admin():
    principal = AgentPrincipal(
        session_id="s1",
        agent_id="agent1",
        owner_user_id="owner1",
        owner_email="owner@example.com",
        intersection={},
    )
    assert classify_credential(principal) == CREDENTIAL_AGENT_PAT
    ctx = build_auth_context(principal)
    assert ctx.credential == CREDENTIAL_AGENT_PAT
    # A restricted principal never inherits admin authority (C2.2), even if
    # the owner is themselves an admin — build_auth_context must not even ask
    # is_user_admin(owner_id) for this identity question.
    assert ctx.is_admin is False
    assert ctx.admin_elevated is False
    assert ctx.account_id == "owner1"
    assert ctx.email == "owner@example.com"


def test_agent_principal_prefers_the_caller_driving_the_turn():
    """C2.3: a shared agent's caller_* names whoever is actually driving this
    turn, distinct from the agent's owner."""
    principal = AgentPrincipal(
        session_id="s1",
        agent_id="agent1",
        owner_user_id="owner1",
        owner_email="owner@example.com",
        intersection={},
        caller_user_id="caller1",
        caller_email="caller@example.com",
    )
    ctx = build_auth_context(principal)
    assert ctx.account_id == "caller1"
    assert ctx.email == "caller@example.com"


def test_features_carry_the_rail_gates():
    ctx = build_auth_context({"id": "u1", "email": "a@example.com"})
    assert set(ctx.features) == {
        "can_chat",
        "can_agent_profiles",
        "can_news",
        "can_agnes_features",
        "password_auth",
        "data_apps",
    }


def test_is_user_admin_failure_logs_a_warning(caplog, monkeypatch):
    """task-13 brief parked item (Task 1 Minor 13): a swallowed
    `is_user_admin` failure must be OBSERVABLE, not silently downgraded to
    "not admin" with no trace — an admin who mysteriously loses elevated
    access should show up in logs, not only in a support ticket."""
    import logging

    def _boom(uid, conn):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr("app.auth.access.is_user_admin", _boom)
    with caplog.at_level(logging.WARNING, logger="app.auth_context"):
        ctx = build_auth_context({"id": "u1", "email": "a@example.com"})
    assert ctx.is_admin is False
    assert any("is_user_admin" in r.message and "u1" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# `can_chat` — the rail's own gate, not a second opinion (Devin #2529 r10)
# ---------------------------------------------------------------------------


class _FakeChatConfig:
    def __init__(self, enabled: bool):
        self.enabled = enabled


def _request_with_chat(enabled: bool):
    """A stand-in carrying only what `_compute_can_chat` reads:
    `request.app.state.chat_config`."""
    from types import SimpleNamespace

    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(chat_config=_FakeChatConfig(enabled))))


def test_can_chat_is_false_when_chat_is_disabled(monkeypatch):
    monkeypatch.setattr("app.auth.access.has_explicit_grant", lambda *a, **k: True)
    ctx = build_auth_context({"id": "u1", "email": "a@example.com"}, request=_request_with_chat(False))
    assert ctx.features["can_chat"] is False


def test_can_chat_is_false_without_an_explicit_grant(monkeypatch):
    monkeypatch.setattr("app.auth.access.has_explicit_grant", lambda *a, **k: False)
    ctx = build_auth_context({"id": "u1", "email": "a@example.com"}, request=_request_with_chat(True))
    assert ctx.features["can_chat"] is False


def test_can_chat_is_true_when_enabled_and_granted(monkeypatch):
    monkeypatch.setattr("app.auth.access.has_explicit_grant", lambda *a, **k: True)
    ctx = build_auth_context({"id": "u1", "email": "a@example.com"}, request=_request_with_chat(True))
    assert ctx.features["can_chat"] is True


def test_can_chat_answers_for_the_human_driving_an_agent_turn(monkeypatch):
    """A restricted principal has no dict to hand the rail's predicate; the
    identity actually driving the turn is the one the rail would answer
    for."""
    from app.auth.session_principal import AgentPrincipal

    seen: list = []

    def _grant(user_id, *a, **k):
        seen.append(user_id)
        return True

    monkeypatch.setattr("app.auth.access.has_explicit_grant", _grant)
    principal = AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="owner1",
        owner_email="owner@test.com",
        intersection={},
        caller_user_id="driver1",
        caller_email="driver@test.com",
    )
    ctx = build_auth_context(principal, request=_request_with_chat(True))
    assert ctx.features["can_chat"] is True
    assert seen == ["driver1"]


def test_can_chat_fails_closed_without_a_request(monkeypatch):
    monkeypatch.setattr("app.auth.access.has_explicit_grant", lambda *a, **k: True)
    ctx = build_auth_context({"id": "u1", "email": "a@example.com"})
    assert ctx.features["can_chat"] is False
