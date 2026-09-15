"""build_agent_card — one projection behind the web cards and `agent list`."""

from app.agents_model import build_agent_card
from app.auth_context import (
    CREDENTIAL_SESSION,
    CREDENTIAL_STACK_PAT,
    AuthContext,
)


def _auth(credential=CREDENTIAL_SESSION, uid="u1"):
    return AuthContext(
        user={"id": uid},
        account_id=uid,
        email="a@example.com",
        credential=credential,
        is_admin=False,
        admin_elevated=False,
        features={},
    )


_ROW = {
    "id": "a1",
    "slug": "sales",
    "name": "Sales",
    "status": "ready",
    "role": "Answers revenue questions",
    "knowledge": [{"id": "crm"}],
    "plugins": [{"id": "p1"}, {"id": "p2"}],
    "surfaces": {"web": True},
    "mine": True,
    "is_default": False,
    "owner_user_id": "u1",
}


def test_counts_come_from_the_hydrated_axes():
    card = build_agent_card(_ROW, _auth())
    assert card["counts"] == {"knowledge": 1, "tools": 2, "surfaces": 1}


def test_status_and_role_ride_the_row():
    card = build_agent_card(_ROW, _auth())
    assert card["status"] == "ready"
    assert card["role"] == "Answers revenue questions"


def test_a_row_without_a_slug_says_so_explicitly():
    card = build_agent_card({**_ROW, "slug": None}, _auth())
    assert card["slug"] is None


def test_ownership_kinds():
    assert build_agent_card(_ROW, _auth())["ownership"]["kind"] == "mine"
    assert build_agent_card({**_ROW, "is_default": True}, _auth())["ownership"]["kind"] == "default"
    shared = build_agent_card({**_ROW, "mine": False, "owner_name": "Dana"}, _auth())
    assert shared["ownership"] == {"kind": "shared", "owner_name": "Dana"}


def test_a_pat_caller_is_told_management_lives_in_the_browser():
    card = build_agent_card(_ROW, _auth(CREDENTIAL_STACK_PAT))
    for action in ("edit", "delete"):
        assert card["management"][action]["available"] is False
        assert card["management"][action]["location"] == "browser"
        assert card["management"][action]["reason"] == "interactive_session_required"
        assert card["management"][action]["path"] == "/agents?open=a1"


def test_a_session_caller_may_manage_their_own_agent():
    card = build_agent_card(_ROW, _auth())
    assert card["management"]["edit"]["available"] is True
    assert card["management"]["delete"]["available"] is True


def test_the_default_agent_is_never_deletable():
    card = build_agent_card({**_ROW, "is_default": True}, _auth())
    assert card["management"]["delete"]["available"] is False
    assert card["management"]["delete"]["reason"] == "default_agent_undeletable"
