"""``_require_owner`` on the design-systems API (review B-1).

A restricted principal (an ``AgentPrincipal`` and friends) acts as the human
it is scoped to for OWNERSHIP, but never inherits that human's Admin
god-mode — the same rule ``app.publications.access._is_admin`` and
``app.auth.access.require_admin`` apply.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api import design_systems as ds


class _Principal:  # stands in for AgentPrincipal / SessionPrincipal / DataAppViewerPrincipal
    pass


@pytest.fixture(autouse=True)
def _principal_types(monkeypatch):
    monkeypatch.setattr("app.auth.session_principal.PRINCIPAL_TYPES", (_Principal,))


def test_restricted_principal_of_an_admin_cannot_manage_someone_elses_design_system(monkeypatch):
    monkeypatch.setattr(ds, "human_id", lambda user: "admin-human")
    monkeypatch.setattr(ds, "is_user_admin", lambda uid: True)
    with pytest.raises(HTTPException) as exc:
        ds._require_owner(_Principal(), {"owner_user_id": "someone-else"})
    assert exc.value.status_code == 403


def test_restricted_principal_may_act_on_its_own_humans_design_system(monkeypatch):
    monkeypatch.setattr(ds, "human_id", lambda user: "the-human")
    monkeypatch.setattr(ds, "is_user_admin", lambda uid: False)
    ds._require_owner(_Principal(), {"owner_user_id": "the-human"})  # no raise


def test_plain_admin_user_still_passes(monkeypatch):
    monkeypatch.setattr(ds, "human_id", lambda user: "admin1")
    monkeypatch.setattr(ds, "is_user_admin", lambda uid: True)
    ds._require_owner({"id": "admin1", "is_admin": True}, {"owner_user_id": "someone-else"})  # no raise


def test_plain_non_owner_is_refused(monkeypatch):
    monkeypatch.setattr(ds, "human_id", lambda user: "u2")
    monkeypatch.setattr(ds, "is_user_admin", lambda uid: False)
    with pytest.raises(HTTPException):
        ds._require_owner({"id": "u2"}, {"owner_user_id": "u1"})
