"""``_require_owner`` on the design-systems API (review B-1, review #4).

A restricted principal (an ``AgentPrincipal`` and friends) never acts as the
human it is scoped to: not for that human's Admin god-mode (B-1, the same
rule ``app.auth.access.require_admin`` applies), and — since review #4 — not
for that human's OWNERSHIP either, which handed an agent with an empty scope
the person's whole design-system authority. Every mutation needs a person.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api import design_systems as ds
from app.auth.session_principal import AgentPrincipal, SessionPrincipal


def _agent() -> AgentPrincipal:
    return AgentPrincipal(
        session_id="s", agent_id="a", owner_user_id="the-human", owner_email="h@example.com", intersection={}
    )


def _co_session() -> SessionPrincipal:
    return SessionPrincipal(
        session_id="s",
        participant_user_ids=["the-human", "other"],
        participant_emails=["h@example.com", "o@example.com"],
        intersection={},
    )


@pytest.mark.parametrize("make", [_agent, _co_session], ids=["agent", "co-session"])
def test_restricted_principal_of_an_admin_cannot_manage_someone_elses_design_system(monkeypatch, make):
    monkeypatch.setattr(ds, "is_user_admin", lambda uid: True)
    with pytest.raises(HTTPException) as exc:
        ds._require_owner(make(), {"owner_user_id": "someone-else"})
    assert exc.value.status_code == 403


@pytest.mark.parametrize("make", [_agent, _co_session], ids=["agent", "co-session"])
def test_restricted_principal_cannot_act_on_its_own_humans_design_system(monkeypatch, make):
    monkeypatch.setattr(ds, "is_user_admin", lambda uid: False)
    with pytest.raises(HTTPException) as exc:
        ds._require_owner(make(), {"owner_user_id": "the-human"})
    assert exc.value.status_code == 403
    assert exc.value.detail["error"] == "principal_not_supported"


@pytest.mark.parametrize(
    ("is_admin", "user", "owner"),
    [
        pytest.param(True, {"id": "admin1", "is_admin": True}, "someone-else", id="plain-admin"),
        pytest.param(False, {"id": "u1"}, "u1", id="plain-owner"),
    ],
)
def test_a_plain_admin_or_owner_passes(monkeypatch, is_admin, user, owner):
    monkeypatch.setattr(ds, "is_user_admin", lambda uid: is_admin)
    assert ds._require_owner(user, {"owner_user_id": owner}) is None


def test_plain_non_owner_is_refused(monkeypatch):
    monkeypatch.setattr(ds, "is_user_admin", lambda uid: False)
    with pytest.raises(HTTPException):
        ds._require_owner({"id": "u2"}, {"owner_user_id": "u1"})
