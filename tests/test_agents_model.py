"""build_agent_card — one projection behind the web cards and `agent list`."""

import app.agents_model as agents_model_module
from app.agents_model import build_agent_card, may_manage_agent
from app.auth_context import (
    CREDENTIAL_AGENT_PAT,
    CREDENTIAL_SESSION,
    CREDENTIAL_STACK_PAT,
    CREDENTIAL_USER_PAT,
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
    assert card["counts"] == {"knowledge": 1, "tools": 2, "surfaces": 1, "schedules": 0}


def test_status_and_role_ride_the_row():
    card = build_agent_card(_ROW, _auth())
    assert card["status"] == "ready"
    assert card["role"] == "Answers revenue questions"


def test_a_row_without_a_slug_says_so_explicitly():
    card = build_agent_card({**_ROW, "slug": None}, _auth())
    assert card["slug"] is None


_SHARED_EXTRAS = {
    "kind": "shared",
    "owner_active": True,
    "via_groups": [],
    "via_everyone": False,
    "via_everyone_added_by": None,
}


def test_ownership_kinds():
    assert build_agent_card(_ROW, _auth())["ownership"]["kind"] == "mine"
    assert build_agent_card({**_ROW, "is_default": True}, _auth())["ownership"]["kind"] == "default"
    shared = build_agent_card({**_ROW, "mine": False, "owner_name": "Dana"}, _auth())
    assert shared["ownership"] == {**_SHARED_EXTRAS, "owner_name": "Dana"}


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


# ─── Review fix round 1 ──────────────────────────────────────────────────────


def test_a_shared_default_agent_keeps_its_owner_name():
    """Important 1 regression pin: precedence must check ownership BEFORE
    `is_default`, or a default agent shared into the caller's group loses
    the "Owned by {name}" label the web page showed before this task —
    `ownership.kind` still says "shared", not "default", for a row the
    caller does not own, regardless of `is_default`."""
    shared_default = {**_ROW, "mine": False, "is_default": True, "owner_name": "Dana"}
    card = build_agent_card(shared_default, _auth())
    assert card["ownership"] == {**_SHARED_EXTRAS, "owner_name": "Dana"}


def test_a_shared_row_with_no_resolved_owner_name_is_still_shared():
    """Minor 5: a shared row whose owner lookup came back empty never
    reports `owner_name: ""` or crashes — just `None`, which the template's
    `ownedByHtml` already falls back to "Shared with you" for."""
    shared_no_name = {**_ROW, "mine": False, "owner_name": None}
    card = build_agent_card(shared_no_name, _auth())
    assert card["ownership"] == {**_SHARED_EXTRAS, "owner_name": None}


def test_zero_tools_and_zero_knowledge_count_correctly():
    """Minor 5: the `c.tools === 1` singular/plural boundary in the
    template starts at 0, not 1 — pin the server side of that boundary."""
    empty = {**_ROW, "knowledge": [], "plugins": []}
    assert build_agent_card(empty, _auth())["counts"] == {"knowledge": 0, "tools": 0, "surfaces": 1, "schedules": 0}


def test_a_list_shaped_surfaces_value_is_counted_by_length():
    """Minor 5: `surfaces` is normally a dict of flags, but `_counts` must
    not crash on a list-shaped value (e.g. a not-yet-hydrated row)."""
    list_surfaces = {**_ROW, "surfaces": ["web", "slack"]}
    assert build_agent_card(list_surfaces, _auth())["counts"]["surfaces"] == 2


def test_an_absent_or_unknown_status_reads_as_draft():
    assert build_agent_card({**_ROW, "status": None}, _auth())["status"] == "draft"
    assert build_agent_card({**_ROW, "status": "archived"}, _auth())["status"] == "draft"


def test_not_owner_reason_on_a_shared_row(monkeypatch):
    """Minor 5: `REASON_NOT_OWNER` had no direct assertion anywhere."""
    monkeypatch.setattr(agents_model_module, "is_admin_manageable_system_agent", lambda row: False)
    shared = {**_ROW, "mine": False, "owner_user_id": "someone-else"}
    card = build_agent_card(shared, _auth())
    for action in ("edit", "delete"):
        assert card["management"][action]["available"] is False
        assert card["management"][action]["reason"] == "not_owner"


def test_user_pat_and_agent_pat_callers_also_see_the_browser_gate():
    """Minor 5: only `stack_pat` was exercised for the non-interactive
    management gate; `user_pat` and `agent_pat` must behave the same."""
    for credential in (CREDENTIAL_USER_PAT, CREDENTIAL_AGENT_PAT):
        card = build_agent_card(_ROW, _auth(credential))
        assert card["management"]["edit"]["available"] is False
        assert card["management"]["edit"]["reason"] == "interactive_session_required"


def test_may_manage_agent_owner_short_circuits_before_any_admin_check():
    """The owner check must not even LOOK at `is_admin` — a non-admin owner
    manages their own agent, and the admin/system-agent branch is reached
    only once ownership already failed (also protects `list_agents`'
    per-row cost: no DB lookup for a row the caller simply owns)."""

    def _boom(row):
        raise AssertionError("is_admin_manageable_system_agent must not run for an owner")

    import app.agents_model as m

    orig = m.is_admin_manageable_system_agent
    m.is_admin_manageable_system_agent = _boom
    try:
        assert may_manage_agent({"owner_user_id": "u1"}, uid="u1", is_admin=False) is True
    finally:
        m.is_admin_manageable_system_agent = orig


def test_may_manage_agent_false_for_a_plain_non_owner_non_admin():
    assert may_manage_agent({"owner_user_id": "other"}, uid="u1", is_admin=False) is False


def test_an_admin_may_manage_the_admin_manageable_system_agent(monkeypatch):
    """Important 4: the card must agree with `_load_agent`'s own carve-out
    for an admin managing a system-owned profile (e.g. memory-curator) —
    the server performs the mutation, so the card must not say `not_owner`."""
    monkeypatch.setattr(agents_model_module, "is_admin_manageable_system_agent", lambda row: True)
    admin_auth = AuthContext(
        user={"id": "admin1"},
        account_id="admin1",
        email="admin@example.com",
        credential=CREDENTIAL_SESSION,
        is_admin=True,
        admin_elevated=True,
        features={},
    )
    foreign_system_row = {**_ROW, "owner_user_id": "system-owner", "mine": False, "is_default": False}
    card = build_agent_card(foreign_system_row, admin_auth)
    assert card["management"]["edit"]["available"] is True
    assert card["management"]["delete"]["available"] is True


def test_a_non_admin_cannot_manage_a_foreign_system_agent_even_if_it_is_manageable(monkeypatch):
    """The `is_admin_manageable_system_agent` carve-out is admin-only — a
    regular caller who happens to share a group with the system agent
    (hence `mine: False`, not an outright 404) still gets `not_owner`."""
    monkeypatch.setattr(agents_model_module, "is_admin_manageable_system_agent", lambda row: True)
    non_admin = _auth(uid="u2")
    foreign_system_row = {**_ROW, "owner_user_id": "system-owner", "mine": False, "is_default": False}
    card = build_agent_card(foreign_system_row, non_admin)
    assert card["management"]["edit"]["available"] is False
    assert card["management"]["edit"]["reason"] == "not_owner"


def test_a_shared_card_carries_the_groups_it_came_through():
    row = {**_ROW, "mine": False, "owner_name": "Dana", "owner_active": False}
    shared = {"via_groups": [{"id": "g1", "name": "Sales Ops"}], "via_everyone": True}
    assert build_agent_card(row, _auth(), shared)["ownership"] == {
        "kind": "shared",
        "owner_name": "Dana",
        "owner_active": False,
        "via_groups": [{"id": "g1", "name": "Sales Ops", "added_by": None}],
        "via_everyone": True,
        "via_everyone_added_by": None,
    }
