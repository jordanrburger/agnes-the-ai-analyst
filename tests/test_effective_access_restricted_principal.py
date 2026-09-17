"""``GET /api/me/effective-access`` under a RESTRICTED principal.

``get_current_user`` hands this route either a plain ``dict`` user row or one
of the three restricted principals (``app/auth/dependencies.py``). The
principals are frozen dataclasses with no ``__getitem__``, so the route's
``user["id"]`` raised ``TypeError`` and the self-scoped read 500'd for every
one of them.

That mattered beyond the status code: ``server_info`` (both MCP transports)
reads this route for its ``is_admin`` and turns any non-200 into an ABSENT
field — "could not tell" — when the truthful answer is a definite no. A
principal asking about its own authority is exactly the caller that must get
an answer.
"""

import pytest
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from app.auth.session_principal import (
    PRINCIPAL_TYPES,
    AgentPrincipal,
    DataAppViewerPrincipal,
    SessionPrincipal,
)

RESTRICTED_PRINCIPALS = [
    SessionPrincipal(
        session_id="s1",
        participant_user_ids=["u1"],
        participant_emails=["u1@example.com"],
        intersection={},
    ),
    AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="u1",
        owner_email="u1@example.com",
        intersection={},
    ),
    DataAppViewerPrincipal(
        slug="app",
        app_id="ap1",
        owner_user_id="u1",
        owner_email="u1@example.com",
        viewer_user_id="u2",
        viewer_email="u2@example.com",
        intersection={},
    ),
]


def test_every_restricted_principal_type_is_covered_here():
    """Adding a fourth principal type must add a case above, not slip through.

    The route branches on ``PRINCIPAL_TYPES`` as a whole, so a new member is
    handled the moment it is added — but only this list proves it *answers*
    rather than 500s, and an uncovered member would leave that unproven.
    """
    assert {type(p) for p in RESTRICTED_PRINCIPALS} == set(PRINCIPAL_TYPES)


@pytest.fixture
def client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app)


@pytest.mark.parametrize("principal", RESTRICTED_PRINCIPALS, ids=lambda p: type(p).__name__)
def test_restricted_principal_reads_a_definite_not_admin(client, shared_app, principal):
    shared_app.dependency_overrides[get_current_user] = lambda: principal
    r = client.get("/api/me/effective-access")

    assert r.status_code == 200, r.text
    body = r.json()
    # A definite no, never an error the caller has to interpret: each of the
    # three narrows its owner's authority and none takes the Admin god-mode
    # short-circuit (see ``AgentPrincipal``'s own docstring).
    assert body["is_admin"] is False
    # Empty, not the owner's: a restricted principal's authority is an
    # intersection rebuilt per request, so replaying the owner's grant graph
    # here would overstate what this credential actually reaches.
    assert body["items"] == []
    assert body["tables"] == []
