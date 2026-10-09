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


def test_owner_and_managers_are_named():
    assert _summary("groups", "none")["who"]["detail"] == "You own it; Leadership can manage."
    other = _summary("groups", "none", viewer_is_owner=False, viewer_level="read")
    assert other["who"]["detail"] == "Alice owns it; Leadership can manage."
    assert _summary("private", "none", viewer_is_owner=False)["who"]["text"] == "Only Alice"


def test_a_person_granted_manage_directly_is_named_in_the_detail_line():
    s = _summary("groups", "none", people=[{"user_id": "u1", "name": "Carol", "level": "manage"}])
    assert s["who"]["detail"] == "You own it; Leadership, Carol can manage."
    reader_only = _summary("groups", "none", people=[{"user_id": "u1", "name": "Carol", "level": "read"}])
    assert reader_only["who"]["detail"] == "You own it; Leadership can manage."


def test_an_everyone_grant_reads_as_the_whole_instance():
    s = _summary("groups", "none", shared_with=[{"name": "Everyone", "level": "read", "is_everyone": True}])
    assert s["who"]["text"] == f"Everyone signed in to {INSTANCE}"


def test_public_with_a_password_says_so_and_badges_the_owner():
    s = _summary("public", "none", has_password=True)
    assert s["who"]["text"] == "Anyone with the link — password required"
    assert s["password_badge"] == "Password-protected — you skip it as owner/manager; others must enter it."
    assert s["password_inert_note"] is None
    reader = _summary("public", "none", has_password=True, viewer_level="read", viewer_is_owner=False)
    assert reader["password_badge"] is None


def test_a_stored_password_on_instance_is_called_out_as_inert():
    s = _summary("groups", "none", has_password=True)
    assert s["password_badge"] is None
    assert "has no effect" in s["password_inert_note"]
    assert "applies again if you switch back to a public link" in s["password_inert_note"]
    assert "password" not in s["who"]["text"]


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


def test_public_snapshot_softens_the_anonymous_warning():
    s = _summary("public", "shared_ok", public_snapshot=True)
    assert "last stored snapshot" in s["checks"][0]["text"]


def test_shared_without_an_account_or_with_a_revoked_one_is_a_danger():
    missing = _summary("groups", "shared_ok", account_name=None, account_audience_names=None)
    assert missing["data"]["text"] == "Same numbers for everyone, but no technical account is chosen yet."
    assert missing["checks"][0]["tone"] == "danger"
    revoked = _summary("groups", "shared_ok", account_audience_names=None)
    assert "no longer allowed to back artifacts" in revoked["data"]["text"]
    assert revoked["checks"][0]["tone"] == "danger"


def test_an_account_that_serves_everyone_says_so():
    s = _summary("everyone", "shared_ok", account_serves_everyone=True)
    assert s["data"]["text"].endswith("That account may serve everyone.")


def test_a_plain_reader_is_not_shown_the_account_or_the_check():
    s = _summary("groups", "shared_exceeded", viewer_level="read", viewer_is_owner=False)
    assert s["data"]["text"] == "Same numbers for everyone, fetched with a technical account."
    assert s["checks"] == [] and s["ok"] is None


@pytest.mark.parametrize("owner_groups", [["g_fin"]])
def test_reach_summary_for_names_the_uncovered_groups_through_the_audience_rule(monkeypatch, owner_groups):
    """The gatherer resolves the gap with `uncovered_groups` — the same
    comparison `audience_covers` enforces on every data call."""
    from app.artifacts import reach_summary
    from src.artifacts import audience

    class _Users:
        def get_by_id(self, user_id):
            return {"id": user_id, "name": "svc-finance"}

        def artifact_audience(self, user_id):
            return ["g_fin"]

    class _Groups:
        def list_all(self):
            return [{"id": "g_fin", "name": "Finance"}, {"id": "g_sales", "name": "Sales"}]

    class _Svc:
        def share_group_ids(self, artifact_id):
            return ["g_fin", "g_sales"]

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())
    monkeypatch.setattr("src.repositories.user_groups_repo", lambda: _Groups())
    monkeypatch.setattr(audience, "everyone_group_id", lambda: "g_everyone")
    monkeypatch.setattr(audience, "_member_group_ids", lambda uid: set(owner_groups))
    monkeypatch.setattr(audience, "_is_admin", lambda groups: False)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"external_access": "allow"})
    monkeypatch.setattr("app.instance_config.get_instance_name", lambda: INSTANCE)

    pub = {
        "id": "pub_1",
        "owner_user_id": "u1",
        "visibility": "instance",
        "instance_audience": "shared",
        "password_hash": None,
        "data_mode": "shared",
        "data_identity_user_id": "svc1",
    }
    s = reach_summary.reach_summary_for(
        pub,
        svc=_Svc(),
        viewer_id="u1",
        level="owner",
        owner_label="Alice",
        shared_with=[{"name": "Finance", "level": "read"}, {"name": "Sales", "level": "read"}],
        data_settings={"data_mode": "shared", "data_identity_user_id": "svc1"},
    )
    assert s["data"]["text"].endswith("That account may serve: Finance.")
    assert s["ok"] is False
    assert s["checks"][0]["text"].startswith("Sales can open this artifact but the account may not serve Sales")


def test_an_owner_the_account_may_not_serve_is_a_danger():
    """The owner reads the artifact with no grant, so the audience rule counts
    them (`owner_covered`); the card has to say why the numbers are blocked."""
    s = _summary("private", "shared_ok", owner_uncovered=True)
    assert s["ok"] is False
    assert s["checks"][0]["tone"] == "danger"
    assert "may not serve Alice, who owns this artifact" in s["checks"][0]["text"]


# -- people (Task 3) ----------------------------------------------------------


def test_reach_summary_names_people_separately():
    """A person shared with directly is named as a person, never folded into
    "Only people in: ..." — that phrasing is reserved for GROUP names."""
    s = _summary("private", "none", people=[{"user_id": "u1", "name": "Alice"}], viewer_is_owner=False)
    assert s["who"]["text"] == "Only Alice"
    two = _summary(
        "private",
        "none",
        people=[{"user_id": "u1", "name": "Alice"}, {"user_id": "u2", "name": "Bob"}],
        viewer_is_owner=False,
    )
    assert two["who"]["text"] == "Only Alice and Bob"


def test_reach_summary_combines_groups_and_people():
    s = _summary(
        "groups",
        "none",
        people=[{"user_id": "u1", "name": "Bob"}, {"user_id": "u2", "name": "Alice"}],
    )
    assert s["who"]["text"] == "Only people in: Finance and Leadership, plus Bob and Alice (shared directly)"


def test_reach_summary_reports_uncovered_people():
    s = _summary(
        "private",
        "shared_ok",
        people=[{"user_id": "u1", "name": "Carol"}],
        uncovered_people_names=["Carol"],
    )
    assert s["ok"] is False
    danger = next(c["text"] for c in s["checks"] if c["tone"] == "danger")
    assert danger.startswith("Carol can open this artifact directly but the account may not serve")


def test_reach_summary_for_names_uncovered_people(monkeypatch):
    """``reach_summary_for`` resolves the person gap through
    ``uncovered_users`` (:mod:`src.artifacts.audience`), the same comparison
    the data routes enforce, and maps the id back to the display name."""
    from app.artifacts import reach_summary
    from src.artifacts import audience

    class _Users:
        def get_by_id(self, user_id):
            return {"id": user_id, "name": "svc-finance"}

        def artifact_audience(self, user_id):
            return ["g_fin"]

    class _Groups:
        def list_all(self):
            return [{"id": "g_fin", "name": "Finance"}]

    class _Svc:
        def share_group_ids(self, artifact_id):
            return []

        def share_user_ids(self, artifact_id):
            return ["u_carol"]

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())
    monkeypatch.setattr("src.repositories.user_groups_repo", lambda: _Groups())
    monkeypatch.setattr(audience, "everyone_group_id", lambda: "g_everyone")
    # The owner ("u1") IS covered, so this isolates the person-gap path.
    monkeypatch.setattr(audience, "_member_group_ids", lambda uid: {"g_fin"} if uid == "u1" else set())
    monkeypatch.setattr(audience, "_is_admin", lambda groups: False)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"external_access": "allow"})
    monkeypatch.setattr("app.instance_config.get_instance_name", lambda: INSTANCE)

    pub = {
        "id": "pub_1",
        "owner_user_id": "u1",
        "visibility": "instance",
        "instance_audience": "shared",
        "password_hash": None,
        "data_mode": "shared",
        "data_identity_user_id": "svc1",
    }
    s = reach_summary.reach_summary_for(
        pub,
        svc=_Svc(),
        viewer_id="u1",
        level="owner",
        owner_label="Alice",
        shared_with=[],
        data_settings={"data_mode": "shared", "data_identity_user_id": "svc1"},
        people=[{"user_id": "u_carol", "name": "Carol"}],
    )
    assert s["ok"] is False
    danger = next(c["text"] for c in s["checks"] if c["tone"] == "danger")
    assert danger.startswith("Carol can open this artifact directly")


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
