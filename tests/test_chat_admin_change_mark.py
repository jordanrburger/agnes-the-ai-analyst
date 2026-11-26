import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.auth import admin_gate, critical_actions
from app.auth.dependencies import refuse_agent_surface_credential
from app.auth.jwt import create_access_token
from app.auth.pat_resolver import resolve_token_to_user

BOUND = {"user_id": "u1", "chat_session_id": "s1"}
ALLOW = {"id": "c1", "category": "authority_graph", "policy": "allow", **BOUND}
ASKED = {"id": "c1", "category": "knowledge", "policy": "ask", "approved": True, **BOUND}


def _request(mark=None, token=None):
    headers = [(b"authorization", f"Bearer {token}".encode())] if token else []
    scope = {"type": "http", "method": "POST", "path": "/", "headers": headers, "state": {}, "app": object()}
    if mark is not None:
        scope["state"]["admin_change"] = mark
    return Request(scope)


def _chat_token(**claims):
    return create_access_token(
        "u1",
        "a@example.com",
        typ="session",
        extra_claims={"scope": "chat", "chat_session_id": "s1", "admin_gate_closed": True, **claims},
    )


def _route(monkeypatch, kind):
    from app.auth import admin_routes

    monkeypatch.setattr(admin_routes, "classify", lambda *_a: admin_routes.RouteClass(kind, "/x", None, None, False))


def test_refuse_agent_surface_credential_passes_only_with_the_mark(monkeypatch):
    _route(monkeypatch, "admin")
    token = _chat_token()
    with pytest.raises(HTTPException):
        refuse_agent_surface_credential(_request(token=token))
    refuse_agent_surface_credential(_request(mark=ALLOW, token=token))
    with pytest.raises(HTTPException):
        refuse_agent_surface_credential(_request(mark={"id": "c1"}, token=token))


def test_the_mark_is_honoured_only_on_a_non_fixed_route(monkeypatch):
    token = _chat_token()
    for kind in ("fixed_deny", "pass"):
        _route(monkeypatch, kind)
        with pytest.raises(HTTPException):
            refuse_agent_surface_credential(_request(mark=ALLOW, token=token))
    _route(monkeypatch, "admin_on_refusal")
    refuse_agent_surface_credential(_request(mark=ALLOW, token=token))


@pytest.mark.parametrize(
    "mark",
    [
        {**ALLOW, "policy": "deny"},
        {**ALLOW, "policy": "ask"},
        {**ASKED, "approved": False},
        {**ALLOW, "user_id": "u2"},
        {**ALLOW, "chat_session_id": "s2"},
        {"id": "c1", "category": "knowledge", "policy": "allow"},
    ],
)
def test_a_mark_without_a_decision_or_for_another_credential_is_not_verified(mark):
    token = _chat_token()
    payload = {"sub": "u1", "chat_session_id": "s1"}
    assert admin_gate.verified_admin_change(_request(mark=mark, token=token), payload, bound=True) is None
    assert admin_gate.verified_admin_change(_request(mark=ALLOW, token=token), payload, bound=True) is not None


def test_an_allow_is_not_the_persons_ok_but_a_clicked_ask_is(monkeypatch):
    from app.chat import approval_level

    monkeypatch.setattr(approval_level, "enabled", lambda: True)
    monkeypatch.setattr(critical_actions, "is_agent_credential", lambda _r, _u: True)
    monkeypatch.setattr(critical_actions, "take_person_ok", lambda *_a, **_k: False)
    monkeypatch.setattr("app.artifacts.access.human_id", lambda _u: "u1")
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **_k: None)
    token = _chat_token()
    user = {"id": "u1"}
    allow = {**ALLOW, "category": "knowledge"}
    with pytest.raises(HTTPException):
        critical_actions.require_person_ok(_request(mark=allow, token=token), user, what="x", resource="r")
    with pytest.raises(HTTPException):
        critical_actions.require_person_ok(
            _request(mark={**ASKED, "approved": False}, token=token), user, what="x", resource="r"
        )
    critical_actions.require_person_ok(_request(mark=ASKED, token=token), user, what="x", resource="r")


def test_a_token_carrying_the_claim_is_refused_without_the_mark():
    token = _chat_token(admin_change="c1")
    assert resolve_token_to_user(None, token, request=_request(token=token)) == (None, "invalid_token")
    assert resolve_token_to_user(None, token, request=_request(mark=ALLOW, token=token)) == (None, "invalid_token")
    wrong = {**ASKED, "id": "c2"}
    assert resolve_token_to_user(None, token, request=_request(mark=wrong, token=token)) == (None, "invalid_token")


def test_the_withheld_box_collects_kinds_only_while_open():
    admin_gate.note_withheld("ignored")
    assert admin_gate.withheld_kinds() == ()
    box = admin_gate.open_withheld_box()
    try:
        admin_gate.note_withheld("require_admin")
        admin_gate.note_withheld("require_admin")
        admin_gate.note_withheld("god_mode:table")
        assert admin_gate.withheld_kinds() == ("require_admin", "god_mode:table")
    finally:
        admin_gate.reset_withheld_box(box)
    assert admin_gate.withheld_kinds() == ()


def test_eligibility_walks_the_preconditions_and_fails_closed(monkeypatch):
    import app.secrets_vault as vault
    from app import switches

    chat = {"admin_gate_closed": True, "scope": "chat", "typ": "session", "chat_session_id": "s1", "sub": "u1"}
    eligible = {"value": True}
    monkeypatch.setattr(admin_gate, "chat_admin_writes_session_eligible", lambda _s, _u: eligible["value"])
    monkeypatch.setattr(vault, "can_store_secrets", lambda: True)
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda n: False if n == "data_apps_allow_same_origin" else real(n))
    assert admin_gate.chat_admin_change_eligibility(chat, "POST") == "eligible"
    for method in ("GET", "HEAD", "OPTIONS"):
        assert admin_gate.chat_admin_change_eligibility(chat, method) is None
    assert admin_gate.chat_admin_change_eligibility({**chat, "admin_gate_closed": False}, "POST") is None
    assert admin_gate.chat_admin_change_eligibility({**chat, "scope": "mcp-oauth"}, "POST") is None
    assert admin_gate.chat_admin_change_eligibility({**chat, "typ": "pat"}, "POST") is None
    assert admin_gate.chat_admin_change_eligibility({**chat, "chat_session_id": None}, "POST") is None
    assert admin_gate.chat_admin_change_eligibility(None, "POST") is None
    monkeypatch.setattr(vault, "can_store_secrets", lambda: False)
    assert admin_gate.chat_admin_change_eligibility(chat, "POST") == "no_vault_key"
    monkeypatch.setattr(switches, "switch_value", lambda n: True if n == "data_apps_allow_same_origin" else real(n))
    assert admin_gate.chat_admin_change_eligibility(chat, "POST") == "same_origin_apps"
    eligible["value"] = False
    assert admin_gate.chat_admin_change_eligibility(chat, "POST") is None


def test_the_three_switches_and_postgres_gate_the_writes(monkeypatch):
    from app import switches

    import app.secrets_vault as vault

    flags = {
        "chat_admin_writes": True,
        "chat_admin_reads": True,
        "chat_broker_admin_reads": True,
        "data_apps_allow_same_origin": False,
    }
    monkeypatch.setattr(vault, "can_store_secrets", lambda: True)
    monkeypatch.setattr(switches, "switch_value", lambda n: flags[n])
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    assert admin_gate.chat_admin_writes_on() is True
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    assert admin_gate.chat_admin_writes_on() is False
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    for name in ("chat_admin_writes", "chat_admin_reads", "chat_broker_admin_reads"):
        off = {**flags, name: False}
        monkeypatch.setattr(switches, "switch_value", lambda n, off=off: off[n])
        assert admin_gate.chat_admin_writes_on() is False
    monkeypatch.setattr(switches, "switch_value", lambda n: True if n == "data_apps_allow_same_origin" else flags[n])
    assert admin_gate.chat_admin_writes_on() is False
    monkeypatch.setattr(switches, "switch_value", lambda n: flags[n])
    monkeypatch.setattr(vault, "can_store_secrets", lambda: False)
    assert admin_gate.chat_admin_writes_on() is False
