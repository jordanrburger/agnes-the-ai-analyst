"""The detail page's "Who sees what" card — its plain-language text in
every reach x data combination (PO feedback, 2026-09-23).

`compose_reach_summary` is pure: the route resolves names and the audience
gap (through `src/artifacts/audience.py`, the rule that enforces it) and
this only turns them into sentences. So the table below is the whole
contract of what an owner is told.
"""

from __future__ import annotations

import pytest

from app.artifacts.reach_summary import compose_reach_summary

INSTANCE = "Acme Analyst"

REACH = {
    "public": {"visibility": "public", "instance_audience": "shared", "shared_with": []},
    "everyone": {"visibility": "instance", "instance_audience": "everyone", "shared_with": []},
    "groups": {
        "visibility": "instance",
        "instance_audience": "shared",
        "shared_with": [
            {"name": "Finance", "level": "read", "is_everyone": False},
            {"name": "Leadership", "level": "manage", "is_everyone": False},
        ],
    },
    "private": {"visibility": "instance", "instance_audience": "shared", "shared_with": []},
}

DATA = {
    "none": {"data_mode": "none"},
    "shared_ok": {
        "data_mode": "shared",
        "account_name": "svc-finance",
        "account_audience_names": ["Finance", "Leadership"],
        "uncovered_names": [],
    },
    "shared_exceeded": {
        "data_mode": "shared",
        "account_name": "svc-finance",
        "account_audience_names": ["Finance"],
        "uncovered_names": ["Sales"],
    },
    "viewer": {"data_mode": "viewer"},
}


def _summary(reach: str, data: str, **over):
    kwargs = {
        "has_password": False,
        "external_denied": False,
        "instance_name": INSTANCE,
        "viewer_level": "owner",
        "viewer_is_owner": True,
        "owner_label": "Alice",
        "account_name": None,
        "account_audience_names": None,
        "account_serves_everyone": False,
        "uncovered_names": [],
        "public_snapshot": False,
        **REACH[reach],
        **DATA[data],
    }
    kwargs.update(over)
    return compose_reach_summary(**kwargs)


WHO = {
    "public": "Anyone with the link",
    "everyone": f"Everyone signed in to {INSTANCE}",
    "groups": "Only people in: Finance, Leadership",
    "private": "Only you",
}
LIVE = {
    "none": "No live data.",
    "shared_ok": (
        "Same numbers for everyone, fetched as the technical account svc-finance. "
        "That account may serve: Finance, Leadership."
    ),
    "shared_exceeded": (
        "Same numbers for everyone, fetched as the technical account svc-finance. That account may serve: Finance."
    ),
    "viewer": "Each reader sees their own numbers, fetched with their own access.",
}


@pytest.mark.parametrize("reach", list(REACH))
@pytest.mark.parametrize("data", list(DATA))
def test_every_combination_names_who_and_whose_access(reach, data):
    s = _summary(reach, data)
    assert s["who"]["text"] == WHO[reach]
    assert s["data"]["text"] == LIVE[data]
    tones = {c["tone"] for c in s["checks"]}
    if data == "shared_exceeded":
        assert "danger" in tones and s["ok"] is False
        danger = next(c["text"] for c in s["checks"] if c["tone"] == "danger")
        assert danger.startswith("Sales can open this artifact but the account may not serve Sales")
        assert "Narrow the sharing or ask an admin to widen the account's audience." in danger
    elif reach == "public" and data in ("shared_ok", "viewer"):
        # Anonymous readers have no identity to fetch numbers with.
        assert tones == {"warn"} and s["ok"] is False
        assert "Anonymous readers never see the numbers" in s["checks"][0]["text"]
    else:
        assert s["ok"] is True
        assert [c["tone"] for c in s["checks"]] == ["ok"]
        assert s["checks"][0]["text"].startswith("OK")


def test_external_access_deny_says_only_the_shared_people_can_open_a_stored_public_artifact():
    s = _summary("public", "shared_ok", external_denied=True)
    assert s["who"]["text"].startswith("Only you")
    assert "public links are turned off on this instance" in s["who"]["text"]
    assert "signed in" not in s["who"]["text"]
    assert s["ok"] is True


def test_external_access_deny_names_the_groups_a_stored_public_artifact_is_shared_with():
    groups = REACH["groups"]["shared_with"]
    s = _summary("public", "none", external_denied=True, shared_with=groups)
    assert s["who"]["text"].startswith("Only people in: Finance, Leadership")
    assert "turned off" in s["who"]["text"]


def test_external_access_deny_ignores_the_instance_audience_of_a_stored_public_artifact():
    s = _summary("public", "none", external_denied=True, instance_audience="everyone")
    assert not s["who"]["text"].startswith("Everyone signed in")


def test_external_access_deny_keeps_the_password_messages_the_gate_still_enforces():
    s = _summary("public", "none", external_denied=True, has_password=True)
    assert s["who"]["text"].endswith("(public links are turned off on this instance) — password required")
    assert s["password_badge"] is not None
    assert s["password_inert_note"] is None


def test_a_plain_reader_is_not_shown_the_account_or_the_check():
    s = _summary("groups", "shared_exceeded", viewer_level="read", viewer_is_owner=False)
    assert s["data"]["text"] == "Same numbers for everyone, fetched with a technical account."
    assert s["checks"] == [] and s["ok"] is None


def test_an_owner_the_account_may_not_serve_is_a_danger():
    """The owner reads the artifact with no grant, so the audience rule counts
    them (`owner_covered`); the card has to say why the numbers are blocked."""
    s = _summary("private", "shared_ok", owner_uncovered=True)
    assert s["ok"] is False
    assert s["checks"][0]["tone"] == "danger"
    assert "may not serve Alice, who owns this artifact" in s["checks"][0]["text"]


# -- people (Task 3) ----------------------------------------------------------


# -- people are named only to the owner/admin (PR #2961 review) -------------


_TWO_PEOPLE = [
    {"user_id": "u1", "name": "Bob", "level": "read"},
    {"user_id": "u2", "name": "Carol", "level": "manage"},
]


@pytest.mark.parametrize("level", ["read", "contribute", "manage"])
def test_a_non_owner_viewer_gets_a_count_never_a_grantee_name(level):
    """Naming individuals is owner/admin-only (the People list is); anyone
    else — a Reader included — learns only how many people are shared with
    directly, in the who-line and in the can-manage detail."""
    s = _summary("groups", "none", people=_TWO_PEOPLE, viewer_is_owner=False, viewer_level=level)
    assert s["who"]["text"] == "Only people in: Finance and Leadership, plus 2 people shared directly"
    assert s["who"]["detail"] == "Alice owns it; Leadership, 1 person shared directly can manage."
    private = _summary("private", "none", people=_TWO_PEOPLE[:1], viewer_is_owner=False, viewer_level=level)
    assert private["who"]["text"] == "Only 1 person shared directly"
    blob = repr(s) + repr(private)
    assert "Bob" not in blob and "Carol" not in blob


@pytest.mark.parametrize("level", ["owner", "admin"])
def test_the_owner_and_an_admin_still_see_the_grantee_names(level):
    s = _summary("groups", "none", people=_TWO_PEOPLE, viewer_is_owner=level == "owner", viewer_level=level)
    assert s["who"]["text"] == "Only people in: Finance and Leadership, plus Bob and Carol (shared directly)"
    assert "Carol can manage" in s["who"]["detail"]


def test_an_editor_is_warned_about_uncovered_people_without_their_names():
    """A manager who is not the owner still must not be told "OK" while the
    numbers are blocked — but the warning counts the people, never names them."""
    s = _summary(
        "private",
        "shared_ok",
        people=[{"user_id": "u1", "name": "Carol", "level": "read"}],
        uncovered_people_names=["Carol"],
        viewer_is_owner=False,
        viewer_level="manage",
    )
    assert s["ok"] is False
    danger = next(c["text"] for c in s["checks"] if c["tone"] == "danger")
    assert danger.startswith("1 person shared directly can open this artifact but the account may not serve")
    assert "Carol" not in repr(s)
