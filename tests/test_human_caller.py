import pytest

from app.auth.human_caller import HumanCaller, resolve_human_caller
from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal

INTERSECTION = {"table": frozenset({"t1"})}


def _agent(caller_user_id, caller_email):
    return AgentPrincipal(
        session_id="s",
        agent_id="a",
        owner_user_id="owner",
        owner_email="owner@example.com",
        intersection=INTERSECTION,
        caller_user_id=caller_user_id,
        caller_email=caller_email,
    )


CASES = {
    "session_user": ({"id": "u1", "email": "u1@example.com"}, HumanCaller("u1", "u1@example.com")),
    "user_pat": (
        {"id": "u1", "email": "u1@example.com", "pat_kind": "pat", "pat_scope": "x"},
        HumanCaller("u1", "u1@example.com"),
    ),
    "agent_pat": (
        {"id": "u1", "email": "u1@example.com", "pat_kind": "agent_pat", "pat_scope": "agent:a"},
        HumanCaller("u1", "u1@example.com", "agent:a"),
    ),
    "user_without_id": ({"email": "x@example.com"}, None),
    "agent_principal_caller": (
        _agent("watcher", "watcher@example.com"),
        HumanCaller("watcher", "watcher@example.com", INTERSECTION),
    ),
    "agent_principal_schedule_owner_caller": (
        _agent("owner", "owner@example.com"),
        HumanCaller("owner", "owner@example.com", INTERSECTION),
    ),
    "agent_principal_no_caller": (_agent(None, None), None),
    "viewer": (
        DataAppViewerPrincipal(
            slug="s",
            app_id="a",
            owner_user_id="owner",
            owner_email="owner@example.com",
            viewer_user_id="viewer",
            viewer_email="viewer@example.com",
            intersection=INTERSECTION,
        ),
        HumanCaller("viewer", "viewer@example.com"),
    ),
    "co_session": (
        SessionPrincipal(
            session_id="s",
            participant_user_ids=["a", "b"],
            participant_emails=["a@example.com", "b@example.com"],
            intersection=INTERSECTION,
        ),
        None,
    ),
    "unknown": (object(), None),
    "none": (None, None),
}


@pytest.mark.parametrize("principal,expected", list(CASES.values()), ids=list(CASES))
def test_resolve_human_caller(principal, expected):
    assert resolve_human_caller(principal) == expected


def test_read_scope_bypass_needs_explicit_all_surface(monkeypatch):
    from src.sharepoint_access.scope import read_scope_for_request

    monkeypatch.setattr("src.access_policy.is_admin_bypass", lambda principal: True)
    assert not read_scope_for_request({"id": "u1"}).bypass
    assert not read_scope_for_request({"id": "u1", "credential_surface": "stack"}).bypass
    assert read_scope_for_request({"id": "u1", "credential_surface": "all"}).bypass
