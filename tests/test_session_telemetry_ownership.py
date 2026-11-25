import pytest

from src.repositories.client_sessions_pg import Owner
from src.session_telemetry.otlp import LogRecord
from src.session_telemetry.ownership import ClientIdentity, SessionClaims, claims_from_logs, resolve_owner

PERSON = {"id": "u-anna", "email": "anna@example.com", "kind": "human", "active": True}
SERVICE = {"id": "u-fleet", "email": "fleet@service.local", "kind": "service"}
JANE = {"id": "u-jane", "email": "jane@example.com", "kind": "human", "active": True}
USERS = {"anna@example.com": PERSON, "jane@example.com": JANE}
BY_ID = {
    "u-jane": JANE,
    "u-gone": {**JANE, "id": "u-gone", "active": False},
    "u-bot": {**JANE, "id": "u-bot", "kind": "service"},
}


def _claims(**kw):
    base = {
        "client": "claude_code",
        "client_session_id": "s1",
        "identity": ClientIdentity("install", "i1"),
        "management_email": None,
        "client_email": None,
    }
    base.update(kw)
    return SessionClaims(**base)


def test_a_person_token_is_verified():
    assert resolve_owner(
        PERSON,
        _claims(management_email="jane@example.com"),
        user_by_email=USERS.get,
        user_by_id=BY_ID.get,
        assigned_user_id=None,
    ) == Owner("u-anna", "token", None)


def test_a_shared_token_with_a_management_e_mail_is_claimed():
    owner = resolve_owner(
        SERVICE,
        _claims(management_email="Jane@Example.com"),
        user_by_email=lambda e: USERS.get(e.lower()),
        user_by_id=BY_ID.get,
        assigned_user_id=None,
    )
    assert (owner.user_id, owner.source) == ("u-jane", "management")


def test_a_shared_token_falls_back_to_the_client_e_mail():
    owner = resolve_owner(
        SERVICE,
        _claims(client_email="anna@example.com"),
        user_by_email=USERS.get,
        user_by_id=BY_ID.get,
        assigned_user_id=None,
    )
    assert (owner.user_id, owner.source) == ("u-anna", "client")


def test_an_unknown_e_mail_falls_back_to_the_admin_assignment():
    owner = resolve_owner(
        SERVICE,
        _claims(client_email="nobody@example.com"),
        user_by_email=USERS.get,
        user_by_id=BY_ID.get,
        assigned_user_id="u-jane",
    )
    assert (owner.user_id, owner.source) == ("u-jane", "admin")


@pytest.mark.parametrize("assigned", ["u-gone", "u-bot", "u-missing"])
def test_an_assignment_to_an_account_that_is_no_longer_an_active_person_is_ignored(assigned):
    owner = resolve_owner(SERVICE, _claims(), user_by_email=USERS.get, user_by_id=BY_ID.get, assigned_user_id=assigned)
    assert owner == Owner(None, None, None)


def test_nothing_known_is_unassigned():
    owner = resolve_owner(SERVICE, _claims(), user_by_email=USERS.get, user_by_id=BY_ID.get, assigned_user_id=None)
    assert owner == Owner(None, None, None)


def _record(attrs, resource=None, service="claude-code"):
    return LogRecord(service=service, resource={"service.name": service, **(resource or {})}, attrs=attrs, time_ns=1)


def test_claims_pick_the_strongest_identity_and_the_management_attribute():
    records = [
        _record(
            {
                "session.id": "s1",
                "event.name": "user_prompt",
                "user.id": "install-1",
                "user.email": "anna@example.com",
                "user.account_uuid": "acc-1",
            },
            {"agnes.user": "jane@example.com"},
        ),
        _record(
            {"conversation.id": "c1", "event.name": "codex.user_prompt", "user.email": "jane@example.com"},
            service="codex_exec",
        ),
    ]
    claims = claims_from_logs(records)
    assert claims[("claude_code", "s1")].identity == ClientIdentity("account", "acc-1")
    assert claims[("claude_code", "s1")].management_email == "jane@example.com"
    assert claims[("claude_code", "s1")].client_email == "anna@example.com"
    assert claims[("codex", "c1")].identity == ClientIdentity("email", "jane@example.com")


def test_desktop_code_tab_sessions_are_claimed_as_claude_code():
    claims = claims_from_logs(
        [
            _record(
                {"session.id": "s1", "event.name": "user_prompt", "user.email": "anna@example.com"},
                service="claude-code-desktop",
            )
        ]
    )
    assert claims[("claude_code", "s1")].identity == ClientIdentity("email", "anna@example.com")


def test_the_ingest_keeps_no_session_of_a_client_the_sensitivity_gate_does_not_know(monkeypatch):
    from src.session_telemetry import cowork
    from src.session_telemetry.clients import STORED_CLIENTS
    from src.session_telemetry.ingest import _decode
    from tests.session_telemetry_fixtures import cowork_batch

    monkeypatch.setattr(cowork, "enabled", lambda: True)
    body = cowork_batch("cw-gate")
    events, claims = _decode("logs", body)
    assert events and claims and {e.client for e in events} | {k[0] for k in claims} <= set(STORED_CLIENTS)

    monkeypatch.setattr(cowork, "CLIENT", "unlisted")
    assert _decode("logs", body) == ([], {})
