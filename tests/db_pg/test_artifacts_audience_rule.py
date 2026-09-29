"""The audience rule: sharing a ``shared``-mode artifact beyond its backing
account's ``artifact_audience`` is refused, from BOTH directions (Task 4,
spec §2.1/§2.3) — and every successful artifact share bumps
``share_generation``.
"""

from __future__ import annotations

import pytest

from app.artifacts.access import audience_ok
from tests.artifacts.fakes import FakeObjectStore


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_store(monkeypatch) -> FakeObjectStore:
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch, fake_store):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Artifacts/service-account tables are Postgres-only (A3 ratchet)")


# -- unit: audience_ok ------------------------------------------------------


def test_audience_ok_true_when_not_shared():
    assert audience_ok({"data_mode": "none"}, ["g1"]) is True
    assert audience_ok({"data_mode": "viewer"}, ["g1"]) is True


def test_audience_ok_false_without_identity_when_shared():
    assert audience_ok({"data_mode": "shared", "data_identity_user_id": None}, ["g1"]) is False


def test_audience_counts_instance_wide_and_public_reach_as_everyone(monkeypatch):
    """The effective audience is grants PLUS what visibility opens: an
    ``instance``/``everyone`` or ``public`` artifact reaches the Everyone
    group without a grant row, and only an account allowed to serve Everyone
    covers it (spec §2.1)."""

    class _Users:
        def __init__(self) -> None:
            self.audience: list[str] | None = ["g1"]

        def artifact_audience(self, _uid):
            return self.audience

    users = _Users()
    monkeypatch.setattr("src.repositories.users_repo", lambda: users)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _NoDirectGrants())
    monkeypatch.setattr("src.artifacts.audience.everyone_group_id", lambda: "g-all")
    # The owner is in g1, so only the GROUP side of the rule varies below.
    monkeypatch.setattr("src.artifacts.audience._member_group_ids", lambda _uid: {"g1"})
    monkeypatch.setattr("src.artifacts.audience._is_admin", lambda _groups: False)
    base = {"id": "p", "data_mode": "shared", "data_identity_user_id": "svc", "owner_user_id": "owner"}

    assert audience_ok({**base, "visibility": "instance", "instance_audience": "shared"}, ["g1"]) is True
    assert audience_ok({**base, "visibility": "instance", "instance_audience": "shared"}, ["g2"]) is False
    assert audience_ok({**base, "visibility": "instance", "instance_audience": "everyone"}, []) is False
    assert audience_ok({**base, "visibility": "public", "instance_audience": "shared"}, []) is False
    assert audience_ok({**base, "visibility": "instance", "instance_audience": "shared"}, ["everyone"]) is False

    users.audience = ["g-all"]  # Everyone covers any sharing
    assert audience_ok({**base, "visibility": "instance", "instance_audience": "everyone"}, ["g2"]) is True
    assert audience_ok({**base, "visibility": "public", "instance_audience": "shared"}, []) is True


class _Membership:
    """Who is in which group, and who is an Admin — mutable mid-test."""

    def __init__(self) -> None:
        self.groups: dict[str, set[str]] = {"owner": {"sales"}, "fin-owner": {"finance"}}


class _NoDirectGrants:
    """No stored per-user grants — the default `uncovered_users` falls back
    to when a test does not care about the direct-grant path."""

    def share_user_ids(self, _artifact_id):
        return []


@pytest.fixture
def membership(monkeypatch) -> _Membership:
    state = _Membership()

    class _Users:
        def artifact_audience(self, _uid):
            return ["finance"]

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _NoDirectGrants())
    monkeypatch.setattr("src.artifacts.audience.everyone_group_id", lambda: "g-all")
    monkeypatch.setattr("src.artifacts.audience._member_group_ids", lambda uid: set(state.groups.get(uid, set())))
    monkeypatch.setattr("src.artifacts.audience._is_admin", lambda groups: "admins" in groups)
    return state


_PRIVATE = {
    "id": "p",
    "data_mode": "shared",
    "data_identity_user_id": "svc",
    "visibility": "instance",
    "instance_audience": "shared",
}


def test_an_unshared_artifact_still_answers_for_its_owner(membership):
    """Finding: the audience was the sharing groups only, so a PRIVATE
    artifact had an empty audience every account "covered" — a non-Finance
    owner backing their own draft with a Finance-only account read Finance
    rows. The owner always reads the artifact, so the owner is audience."""
    assert audience_ok({**_PRIVATE, "owner_user_id": "owner"}, []) is False
    assert audience_ok({**_PRIVATE, "owner_user_id": "fin-owner"}, []) is True


def test_the_owner_rule_follows_membership_and_ownership_live(membership):
    """Checked on every call, not only at the settings write: the owner
    leaving the allowed group, or the artifact passing to an uncovered owner,
    blocks the data at the next call."""
    artifact = {**_PRIVATE, "owner_user_id": "fin-owner"}
    assert audience_ok(artifact, []) is True
    membership.groups["fin-owner"] = {"sales"}  # left Finance
    assert audience_ok(artifact, []) is False
    membership.groups["fin-owner"] = {"finance"}
    assert audience_ok({**artifact, "owner_user_id": "owner"}, []) is False  # transferred


def test_an_admin_owner_and_an_everyone_account_are_covered(membership, monkeypatch):
    membership.groups["owner"] = {"sales", "admins"}
    assert audience_ok({**_PRIVATE, "owner_user_id": "owner"}, []) is True
    membership.groups["owner"] = {"sales"}

    class _Everyone:
        def artifact_audience(self, _uid):
            return ["g-all"]

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Everyone())
    assert audience_ok({**_PRIVATE, "owner_user_id": "owner"}, []) is True


def test_an_artifact_without_an_owner_fails_closed(membership):
    assert audience_ok({**_PRIVATE, "owner_user_id": None}, []) is False


# -- unit: direct (per-user) grants ------------------------------------------


def test_shared_mode_refuses_uncovered_person(membership):
    """A person directly granted access whose groups the account does not
    serve blocks the numbers, same as an uncovered group (Task 3)."""
    artifact = {**_PRIVATE, "owner_user_id": "fin-owner"}
    assert audience_ok(artifact, [], user_ids=["someone"]) is False


def test_person_covered_via_group_intersection(membership):
    membership.groups["someone"] = {"finance"}
    artifact = {**_PRIVATE, "owner_user_id": "fin-owner"}
    assert audience_ok(artifact, [], user_ids=["someone"]) is True


def test_prospective_empty_user_list_ignores_stored_uncovered_user(membership, monkeypatch):
    """``user_ids=[]`` means the prospective set is empty — a stored direct
    grant to someone the account does not serve must not block a PUT that is
    about to remove it."""

    class _StoredGrants:
        def share_user_ids(self, artifact_id):
            return ["someone"]

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _StoredGrants())
    artifact = {**_PRIVATE, "owner_user_id": "fin-owner"}
    assert audience_ok(artifact, [], user_ids=[]) is True
    # Omitted (the default) falls back to the stored grant, still uncovered.
    assert audience_ok(artifact, []) is False


def test_viewer_mode_always_covered(membership):
    assert audience_ok({"data_mode": "viewer"}, [], user_ids=["someone"]) is True
    assert audience_ok({"data_mode": "none"}, [], user_ids=["someone"]) is True


def test_an_owner_outside_the_audience_cannot_pick_the_account(state_backend, seeded_app_both, fake_store):
    """End to end: the settings write refuses a backing account whose
    audience does not include the owner, and the data route refuses once the
    owner leaves the covered group after the fact."""
    _skip_unless_pg(state_backend)
    c, tok, admin = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    from src.repositories import user_group_members_repo, user_groups_repo

    finance = user_groups_repo().create(name="finance-only")
    account_id = _account_with_audience(c, admin, [finance["id"]], slug="svc-owner")
    pub = c.post("/api/artifacts", json={"markdown": "# Private"}, headers=tok).json()

    refused = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"] == "audience_exceeded"

    user_group_members_repo().add_member("analyst1", finance["id"], source="test")
    ok = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert ok.status_code == 200, ok.text

    user_group_members_repo().remove_member("analyst1", finance["id"])
    blocked = c.get(f"/api/artifacts/{pub['id']}/data", headers=tok)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["error"] == "audience_exceeded"


# -- integration: sharing API refuses beyond the audience -------------------


def _account_with_audience(client, admin_headers, group_ids, slug="svc-aud"):
    r = client.post("/api/admin/service-accounts", json={"name": "svc", "slug": slug}, headers=admin_headers)
    assert r.status_code == 201, r.text
    account_id = r.json()["id"]
    r2 = client.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": group_ids},
        headers=admin_headers,
    )
    assert r2.status_code == 200, r2.text
    return account_id


def test_share_refused_beyond_audience_and_generation_bumps(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok, admin = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="finance")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")

    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()
    generation_0 = c.get(f"/api/artifacts/{pub['id']}/data-settings", headers=tok).json()["share_generation"]

    # Sharing to a group is fine while data is not `shared` at all.
    shared = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"group_ids": [group["id"]]},
        headers=tok,
    )
    assert shared.status_code == 200, shared.text

    # Now switching to `shared` with an account whose audience does not
    # cover the group already shared with is refused from the SETTINGS side.
    account_id = _account_with_audience(c, admin, [])  # no audience at all
    settings = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert settings.status_code == 409, settings.text
    assert settings.json()["detail"]["error"] == "audience_exceeded"

    # Widen the account's audience to cover that group — settings now accept.
    c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": [group["id"]]},
        headers=admin,
    )
    ok = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert ok.status_code == 200, ok.text
    generation_1 = ok.json()["share_generation"]
    assert generation_1 > generation_0

    # Narrow the audience back down, THEN try to widen the SHARE beyond it
    # via the sharing API — same rule, opposite direction.
    c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": []},
        headers=admin,
    )
    other_group = user_groups_repo().create(name="ops-2")
    user_group_members_repo().add_member("analyst1", other_group["id"], source="test")
    r = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"group_ids": [group["id"], other_group["id"]]},
        headers=tok,
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "audience_exceeded"

    # Widen the audience to cover both groups — sharing now succeeds and
    # bumps share_generation again.
    c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": [group["id"], other_group["id"]]},
        headers=admin,
    )
    r2 = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"group_ids": [group["id"], other_group["id"]]},
        headers=tok,
    )
    assert r2.status_code == 200, r2.text

    generation_2 = c.get(f"/api/artifacts/{pub['id']}/data-settings", headers=tok).json()["share_generation"]
    assert generation_2 > generation_1


def test_share_unaffected_when_data_mode_not_shared(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="ops")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")

    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()
    r = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"group_ids": [group["id"]]},
        headers=tok,
    )
    assert r.status_code == 200, r.text


def test_instance_wide_sharing_follows_the_audience_rule(state_backend, seeded_app_both, fake_store):
    """``instance_audience=everyone`` is sharing with Everyone: refused while
    the backing account may not serve Everyone, from the data-settings side
    and the settings side, accepted once it may — and every change of reach
    bumps ``share_generation``."""
    _skip_unless_pg(state_backend)
    c, tok, admin = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    from src.grant_scopes import carrier_group_id
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="finance-2")
    # The owner is audience too: the account must cover them before it
    # covers anybody the artifact is shared with.
    user_group_members_repo().add_member("analyst1", group["id"], source="test")
    everyone = carrier_group_id()
    assert everyone

    wide = c.post("/api/artifacts", json={"markdown": "# Wide", "instance_audience": "everyone"}, headers=tok).json()
    account_id = _account_with_audience(c, admin, [group["id"]], slug="svc-wide")
    r = c.put(
        f"/api/artifacts/{wide['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "audience_exceeded"

    # A narrow artifact accepts the same account, then may not widen itself.
    narrow = c.post("/api/artifacts", json={"markdown": "# Narrow"}, headers=tok).json()
    ok = c.put(
        f"/api/artifacts/{narrow['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert ok.status_code == 200, ok.text
    widen = c.patch(f"/api/artifacts/{narrow['id']}", json={"instance_audience": "everyone"}, headers=tok)
    assert widen.status_code == 409, widen.text
    assert widen.json()["detail"]["error"] == "audience_exceeded"
    public = c.put(f"/api/artifacts/{narrow['id']}/visibility", json={"visibility": "public"}, headers=tok)
    assert public.status_code == 409, public.text

    # An account allowed to serve Everyone covers instance-wide sharing.
    c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": [everyone]},
        headers=admin,
    )
    gen_before = c.get(f"/api/artifacts/{narrow['id']}/data-settings", headers=tok).json()["share_generation"]
    widened = c.patch(f"/api/artifacts/{narrow['id']}", json={"instance_audience": "everyone"}, headers=tok)
    assert widened.status_code == 200, widened.text
    gen_after = c.get(f"/api/artifacts/{narrow['id']}/data-settings", headers=tok).json()["share_generation"]
    assert gen_after > gen_before
    r2 = c.put(
        f"/api/artifacts/{wide['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert r2.status_code == 200, r2.text


def test_level_grant_outside_the_audience_is_refused(state_backend, seeded_app_both, fake_store):
    """A ``contribute``/``manage`` level alone gives read access, so a group
    named ONLY in ``levels`` (not in ``group_ids``) is part of the audience
    the backing account must cover — and a refusal writes nothing."""
    _skip_unless_pg(state_backend)
    c, tok, admin = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    from src.repositories import user_group_members_repo, user_groups_repo

    inside = user_groups_repo().create(name="aud-inside")
    outside = user_groups_repo().create(name="aud-outside")
    for g in (inside, outside):
        user_group_members_repo().add_member("analyst1", g["id"], source="test")

    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()
    account_id = _account_with_audience(c, admin, [inside["id"]], slug="svc-lvl")
    ok = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert ok.status_code == 200, ok.text

    for level in ("contribute", "manage"):
        r = c.put(
            f"/api/sharing/artifact/{pub['id']}",
            json={"group_ids": [inside["id"]], "levels": {outside["id"]: level}},
            headers=tok,
        )
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "audience_exceeded"

    state = c.get(f"/api/sharing/artifact/{pub['id']}", headers=tok).json()
    assert state["group_ids"] == []
    assert not state["levels"]


def test_refused_level_leaves_sharing_unchanged(state_backend, seeded_app_both, fake_store):
    """Everything is validated before anything is written: a ``levels`` group
    the caller may not share into is a 403, and the valid ``group_ids`` in
    the same request are NOT applied."""
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    from src.repositories import user_group_members_repo, user_groups_repo

    mine = user_groups_repo().create(name="lvl-mine")
    foreign = user_groups_repo().create(name="lvl-foreign")  # analyst is not a member
    user_group_members_repo().add_member("analyst1", mine["id"], source="test")

    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()
    before = c.get(f"/api/sharing/artifact/{pub['id']}", headers=tok).json()

    r = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"group_ids": [mine["id"]], "levels": {foreign["id"]: "manage"}},
        headers=tok,
    )
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "group_not_shareable"

    after = c.get(f"/api/sharing/artifact/{pub['id']}", headers=tok).json()
    assert after["group_ids"] == before["group_ids"] == []
    assert after["levels"] == before["levels"]
