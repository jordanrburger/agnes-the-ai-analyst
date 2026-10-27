"""A `store_entity` grant reaches the group it was given to.

It used to be accepted and mean nothing. `POST /api/admin/grants` with
`resource_type=store_entity` returned 201, the row landed in
`resource_grants`, and for the group it changed exactly nothing: 404 on the
item, absent from every listing, and `409 entity_not_approved` on install. The
Required tier built on top of it was worse than inert — it installed, for
every member of the group, something none of them could open.

So the grant now says what it always looked like it said. Private stops
meaning "nobody but me" and starts meaning "not everyone": a granted group can
find the item, open it, and add it. What a grant does NOT do is override
review — a bundle the guardrails blocked stays unreachable, which is the one
property that must survive this change.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

_DESC = "Use when checking whether a store entity grant reaches the group it was given to"
_BODY = "# Shared skill\n\n" + ("This body is long enough to clear the content guardrail's floor. " * 6)


@pytest.fixture
def client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    for d in ("state", "analytics", "extracts"):
        (tmp_path / d).mkdir()
    from src.db import close_system_db

    close_system_db()
    yield TestClient(shared_app)
    close_system_db()


def _user(client, email, *, admin=False):
    from argon2 import PasswordHasher

    from src.db import get_system_db
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.users import UserRepository

    conn = get_system_db()
    uid = email.split("@")[0]
    UserRepository(conn).create(id=uid, email=email, name=uid, password_hash=PasswordHasher().hash("UserPass1!"))
    if admin:
        g = UserGroupsRepository(conn).get_by_name("Admin")
        UserGroupMembersRepository(conn).add_member(uid, g["id"], source="test")
    conn.close()
    t = client.post("/auth/token", json={"email": email, "password": "UserPass1!"})
    assert t.status_code == 200, t.text
    return uid, {"access_token": t.json()["access_token"]}


def _private_entity(client, cookies, name="shared-skill", publisher="user"):
    r = client.post(
        "/api/store/entities/from-markdown",
        cookies=cookies,
        json={
            "name": name,
            "description": _DESC,
            "skill_md": _BODY,
            "access": "private",
            "publisher_kind": publisher,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _group_with(client, admin_cookies, member_email, name="Finance"):
    g = client.post("/api/admin/groups", cookies=admin_cookies, json={"name": name})
    assert g.status_code in (200, 201), g.text
    gid = g.json()["id"]
    m = client.post(f"/api/admin/groups/{gid}/members", cookies=admin_cookies, json={"email": member_email})
    assert m.status_code in (200, 201, 204), m.text
    return gid


def _grant(client, admin_cookies, gid, eid, requirement=None):
    body = {"group_id": gid, "resource_type": "store_entity", "resource_id": eid}
    if requirement:
        body["requirement"] = requirement
    return client.post("/api/admin/grants", cookies=admin_cookies, json=body)


class TestAGrantIsAccess:
    def test_an_ungranted_member_still_sees_nothing(self, client):
        """The control. Without this the rest could pass on a broken gate."""
        _, admin = _user(client, "root@x.com", admin=True)
        _, member = _user(client, "stranger@x.com")
        eid = _private_entity(client, admin)
        assert client.get(f"/api/store/entities/{eid}", cookies=member).status_code == 404

    def test_a_granted_member_can_open_it(self, client):
        aid, admin = _user(client, "root2@x.com", admin=True)
        mid, member = _user(client, "member2@x.com")
        eid = _private_entity(client, admin)
        gid = _group_with(client, admin, f"{mid}@x.com")
        assert _grant(client, admin, gid, eid).status_code == 201
        r = client.get(f"/api/store/entities/{eid}", cookies=member)
        assert r.status_code == 200, r.text

    def test_a_granted_member_finds_it_in_the_listing(self, client):
        aid, admin = _user(client, "root3@x.com", admin=True)
        mid, member = _user(client, "member3@x.com")
        eid = _private_entity(client, admin)
        gid = _group_with(client, admin, f"{mid}@x.com")
        _grant(client, admin, gid, eid)
        body = client.get("/api/store/entities", cookies=member).json()
        items = body if isinstance(body, list) else body.get("items", [])
        assert eid in [e["id"] for e in items], "granted, and still not browsable"

    def test_a_granted_member_can_install_it(self, client):
        aid, admin = _user(client, "root4@x.com", admin=True)
        mid, member = _user(client, "member4@x.com")
        eid = _private_entity(client, admin)
        gid = _group_with(client, admin, f"{mid}@x.com")
        _grant(client, admin, gid, eid)
        r = client.post(f"/api/store/entities/{eid}/install", cookies=member)
        assert r.status_code in (200, 201), r.text

    def test_it_is_then_actually_served(self, client):
        """Install is not serve: the serve chokepoint re-evaluates visibility
        on every read, so a row in `user_store_installs` for an entity that
        path still filters out would be a silent no-op."""
        aid, admin = _user(client, "root5@x.com", admin=True)
        mid, member = _user(client, "member5@x.com")
        eid = _private_entity(client, admin)
        gid = _group_with(client, admin, f"{mid}@x.com")
        _grant(client, admin, gid, eid)
        client.post(f"/api/store/entities/{eid}/install", cookies=member)
        from src.repositories import user_store_installs_repo

        detail = client.get(f"/api/marketplace/flea/{eid}/detail", cookies=member)
        assert detail.json()["installable"] is True, detail.text
        served = user_store_installs_repo().list_for_user(mid, [eid])
        assert eid in [row["id"] for row in served], "installed, and served to nobody"
        # ...and the same call without the grant set serves nothing, which is
        # what proves the set is what did it.
        assert user_store_installs_repo().list_for_user(mid) == []


class TestAGrantIsNotAnOverride:
    def test_a_blocked_bundle_stays_unreachable(self, client):
        """The property that must survive: a grant widens WHO may install,
        never what a bundle the guardrails blocked is allowed to do."""
        aid, admin = _user(client, "root6@x.com", admin=True)
        mid, member = _user(client, "member6@x.com")
        eid = _private_entity(client, admin)
        gid = _group_with(client, admin, f"{mid}@x.com")
        _grant(client, admin, gid, eid)

        from src.db import get_system_db

        conn = get_system_db()
        conn.execute(
            "INSERT INTO store_submissions (id, entity_id, submitter_id, type, name, version, status, created_at) "
            "VALUES ('sub-blocked', ?, ?, 'skill', 'shared-skill', 'v1', 'blocked_llm', CURRENT_TIMESTAMP)",
            [eid, aid],
        )
        conn.close()

        r = client.post(f"/api/store/entities/{eid}/install", cookies=member)
        assert r.status_code == 409, r.text
        from src.repositories import user_store_installs_repo

        assert user_store_installs_repo().list_for_user(mid, [eid]) == [], (
            "a blocked bundle is being served to a granted group"
        )

    def test_a_stranger_is_unaffected_by_someone_elses_grant(self, client):
        aid, admin = _user(client, "root7@x.com", admin=True)
        mid, member = _user(client, "member7@x.com")
        _, outsider = _user(client, "outsider7@x.com")
        eid = _private_entity(client, admin)
        gid = _group_with(client, admin, f"{mid}@x.com")
        _grant(client, admin, gid, eid)
        assert client.get(f"/api/store/entities/{eid}", cookies=outsider).status_code == 404


# ── The builder's side of it ────────────────────────────────────────────────


def test_the_builder_offers_three_tiers():
    """Two tiers were the whole choice — only me, or the entire instance — and
    the middle one is the common case."""
    from pathlib import Path

    page = (Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "skills.html").read_text()
    for tier in ("private", "groups", "everyone"):
        assert f"accessOpt('{tier}'" in page, f"the {tier} tier is missing"
    # "These groups" is a private row plus grants — not a third `access` value
    # the API has never accepted.
    assert "draft.access = tier === 'everyone' ? 'everyone' : 'private';" in page, (
        "the builder is inventing an access value the store API does not take"
    )


def test_the_builder_writes_the_grants_after_the_row_exists():
    from pathlib import Path

    page = (Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "skills.html").read_text()
    assert "'/api/sharing/store_entity/'" in page, "the chosen groups are never granted anything"
    assert "function shareAfterSave" in page
    # A grant that did not land is the difference between "shared with Finance"
    # and "shared with nobody", and it is invisible on the next page.
    assert "Saved, but not shared" in page, "a sharing failure is swallowed"


def test_sharing_a_store_entity_is_owner_scoped_not_admin_only():
    """The author shares their own item with groups they are in; an admin can
    reach any group. That is `app/services/library_sharing.py`'s existing
    containment model — the type was simply excluded from it."""
    from app.services.library_sharing import SHAREABLE_TYPES, _OWNER_RESOLVERS
    from app.resource_types import ResourceType

    assert ResourceType.STORE_ENTITY.value in SHAREABLE_TYPES
    assert ResourceType.STORE_ENTITY.value in _OWNER_RESOLVERS


class TestPrivateIsNeverOrganizationPublished:
    """"Organization" is a trust mark, and a private item has no organization.

    The builder stamped `publisher_kind: 'organization'` on anything an ADMIN
    created, independent of the private/everyone choice they had just made.
    The item really was private — `visibility_status='hidden'`, no
    `resource_grants` row — but its card read "Your organization" with an
    Organization badge, which is how an author who deliberately chose Private
    is told their skill went out to the company.
    """

    def test_admin_private_entity_is_self_published(self, client):
        _, admin = _user(client, "root-pk@x.com", admin=True)
        eid = _private_entity(client, admin, name="kept-to-myself", publisher="organization")

        r = client.get(f"/api/store/entities/{eid}", cookies=admin)
        assert r.status_code == 200, r.text
        assert r.json()["publisher_kind"] == "user", (
            "a private item claimed an organization publisher — the badge says "
            "shared-with-the-company on something only its owner can reach"
        )

    def test_admin_everyone_entity_still_organization_published(self, client):
        """The guard is scoped to private; org publishing itself is untouched."""
        _, admin = _user(client, "root-pk2@x.com", admin=True)
        r = client.post(
            "/api/store/entities/from-markdown",
            cookies=admin,
            json={
                "name": "shared-on-purpose",
                "description": _DESC,
                "skill_md": _BODY,
                "access": "everyone",
                "publisher_kind": "organization",
            },
        )
        assert r.status_code == 201, r.text
        assert r.json()["publisher_kind"] == "organization"


def _guardrails_on(monkeypatch):
    """Turn the guardrail pipeline on for this test.

    Patched on `app.api.store`, which imports both gates into its own
    namespace — patching `app.instance_config` would leave the copies the
    create path actually reads untouched, and every assertion here would
    pass against a pipeline that never ran.
    """
    monkeypatch.setattr("app.api.store.get_guardrails_enabled", lambda: True)
    monkeypatch.setattr("app.api.store.get_guardrails_llm_provider_ready", lambda: True)


class TestPrivateIsNotSubmittedForReview:
    """A Private item enters review when it is PUBLISHED, not when it is made.

    Guardrail review decides whether people OTHER than the owner may reach a
    bundle. A Private entity is reachable by nobody else, so reviewing one at
    creation spends an LLM call on a question no caller can ask — and because
    nothing consumes the resulting `pending_llm` row, the 30-minute reaper
    flips it to `review_error`, so the author ends up looking at a failed
    review of something they never submitted.
    """

    def test_private_creation_schedules_no_review(self, client, monkeypatch):
        from src.repositories.store_submissions import UNPUBLISHED_SUBMISSION_STATUS

        _guardrails_on(monkeypatch)
        calls: list = []
        monkeypatch.setattr(
            "app.api.store._schedule_llm_review",
            lambda *a, **k: calls.append(a),
        )
        _, admin = _user(client, "root-def@x.com", admin=True)
        eid = _private_entity(client, admin, name="never-submitted")

        assert calls == [], "a Private creation put an LLM review on the queue"

        from src.repositories import store_submissions_repo

        subs = store_submissions_repo().list_for_entity(eid)
        assert [s["status"] for s in subs] == [UNPUBLISHED_SUBMISSION_STATUS]

    def test_public_creation_still_schedules_review(self, client, monkeypatch):
        """The other half: publishing IS submitting, and still reviews."""
        _guardrails_on(monkeypatch)
        calls: list = []
        monkeypatch.setattr(
            "app.api.store._schedule_llm_review",
            lambda *a, **k: calls.append(a),
        )
        _, admin = _user(client, "root-def2@x.com", admin=True)
        r = client.post(
            "/api/store/entities/from-markdown",
            cookies=admin,
            json={
                "name": "published-now",
                "description": _DESC,
                "skill_md": _BODY,
                "access": "everyone",
            },
        )
        assert r.status_code == 201, r.text
        assert len(calls) == 1, "publishing skipped the guardrail review"

    def test_the_reaper_leaves_an_unpublished_row_alone(self, client, monkeypatch):
        """Why a distinct status exists at all, rather than parking on pending_llm."""
        from src.store_guardrails.reaper import reap_stuck_llm_reviews

        _guardrails_on(monkeypatch)
        _, admin = _user(client, "root-def3@x.com", admin=True)
        eid = _private_entity(client, admin, name="left-alone")

        reap_stuck_llm_reviews(grace_seconds=0)

        from src.repositories import store_submissions_repo

        statuses = [s["status"] for s in store_submissions_repo().list_for_entity(eid)]
        assert "review_error" not in statuses, (
            "the reaper turned a never-submitted Private row into a review error"
        )

    def test_admin_can_review_an_unpublished_row_before_publishing(self, client, monkeypatch):
        """The admin's publish-time path: Retry accepts the parked status."""
        _guardrails_on(monkeypatch)
        _, admin = _user(client, "root-def4@x.com", admin=True)
        monkeypatch.setattr("app.api.store._schedule_llm_review", lambda *a, **k: None)
        eid = _private_entity(client, admin, name="admin-will-publish")

        from src.repositories import store_submissions_repo

        sub_id = store_submissions_repo().list_for_entity(eid)[0]["id"]
        r = client.post(f"/api/admin/store/submissions/{sub_id}/retry", cookies=admin)
        assert r.status_code not in (409,), (
            f"admin cannot review a Private row before publishing it: {r.text}"
        )


class TestPrivateItemKeepsItsPublisher:
    """Creation coerces a Private item's publisher to `user`, because
    "Organization" is a trust mark and a private item has no organization
    standing behind it. Devin Review on #2434: that invariant held only until
    the first `PUT .../publisher`, which accepted `organization` for any
    visibility and handed the card its trust mark back.
    """

    def test_creation_coerces_organization_to_user(self, client):
        _, admin = _user(client, "pubroot1@x.com", admin=True)
        eid = _private_entity(client, admin, publisher="organization")
        got = client.get(f"/api/store/entities/{eid}", cookies=admin).json()
        assert got["publisher_kind"] == "user"

    def test_publisher_update_refuses_to_org_publish_a_private_item(self, client):
        _, admin = _user(client, "pubroot2@x.com", admin=True)
        eid = _private_entity(client, admin)
        r = client.put(
            f"/api/store/entities/{eid}/publisher",
            cookies=admin,
            json={"publisher_kind": "organization"},
        )
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "private_entity_cannot_be_org_published"
        # And the stored value is untouched — refused, not half-applied.
        got = client.get(f"/api/store/entities/{eid}", cookies=admin).json()
        assert got["publisher_kind"] == "user"

    def test_publisher_update_still_works_the_other_way(self, client):
        """The guard is about one direction only: handing a private item back
        to its author must keep working."""
        _, admin = _user(client, "pubroot3@x.com", admin=True)
        eid = _private_entity(client, admin)
        r = client.put(
            f"/api/store/entities/{eid}/publisher",
            cookies=admin,
            json={"publisher_kind": "user"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["publisher_kind"] == "user"


class TestSharingReleasesTheDeferredReview:
    """A Private upload defers its guardrail review because nobody but the
    owner can reach it. "These groups" is a private row PLUS grants, so the
    moment those grants land the premise is gone and the review has to run
    before the group can install anything (Devin Review on #2434).

    Driven directly rather than through a real upload: whether anything
    defers at all depends on the instance's guardrail settings, and a test
    that quietly skips when they are off would assert nothing exactly where
    this matters.
    """

    def test_a_deferred_submission_is_released_and_queued(self, monkeypatch, tmp_path):
        from app.api import store as store_api
        from src.repositories.store_submissions import UNPUBLISHED_SUBMISSION_STATUS

        scheduled: list = []
        bundle = tmp_path / "bundle"
        bundle.mkdir()

        class _Subs:
            def __init__(self):
                self.status = UNPUBLISHED_SUBMISSION_STATUS

            def latest_for_entity(self, _eid):
                return {"id": "sub-1", "status": self.status}

            def update_status(self, sub_id, *, status, expected_status=None):
                assert sub_id == "sub-1"
                if expected_status is not None and self.status != expected_status:
                    return False
                self.status = status
                return True

        subs = _Subs()
        monkeypatch.setattr(store_api, "store_submissions_repo", lambda: subs)
        monkeypatch.setattr(store_api, "_plugin_dir", lambda _eid: bundle)
        monkeypatch.setattr(store_api, "_schedule_llm_review", lambda bg, sid, d: scheduled.append((sid, d)))
        monkeypatch.setattr("app.instance_config.get_guardrails_enabled", lambda: True)
        monkeypatch.setattr("app.instance_config.get_guardrails_llm_provider_ready", lambda: True)

        assert store_api.release_deferred_review("e1", object()) is True
        assert subs.status == "pending_llm", "it must not stay on the deferred status"
        assert scheduled == [("sub-1", bundle)], "the review itself must be queued, not just the status moved"

    def test_a_submission_that_never_deferred_is_left_alone(self, monkeypatch):
        """The ordinary case: sharing anything else must not re-review it."""
        from app.api import store as store_api

        touched: list = []

        class _Subs:
            def latest_for_entity(self, _eid):
                return {"id": "sub-1", "status": "approved"}

            def update_status(self, *a, **k):
                touched.append(a)
                return True

        monkeypatch.setattr(store_api, "store_submissions_repo", lambda: _Subs())
        monkeypatch.setattr("app.instance_config.get_guardrails_enabled", lambda: True)
        assert store_api.release_deferred_review("e1", object()) is False
        assert touched == []

    def test_an_unready_provider_parks_it_rather_than_approving_it(self, monkeypatch, tmp_path):
        """Guardrails on but no provider: the row moves off the deferred status
        to `pending_llm` for an admin to retry — never to approved, which would
        be a silent auto-approval of an unreviewed bundle."""
        from app.api import store as store_api
        from src.repositories.store_submissions import UNPUBLISHED_SUBMISSION_STATUS

        scheduled: list = []
        bundle = tmp_path / "bundle"
        bundle.mkdir()

        class _Subs:
            def __init__(self):
                self.status = UNPUBLISHED_SUBMISSION_STATUS

            def latest_for_entity(self, _eid):
                return {"id": "sub-1", "status": self.status}

            def update_status(self, _sid, *, status, expected_status=None):
                if expected_status is not None and self.status != expected_status:
                    return False
                self.status = status
                return True

        subs = _Subs()
        monkeypatch.setattr(store_api, "store_submissions_repo", lambda: subs)
        monkeypatch.setattr(store_api, "_plugin_dir", lambda _eid: bundle)
        monkeypatch.setattr(store_api, "_schedule_llm_review", lambda *a: scheduled.append(a))
        monkeypatch.setattr("app.instance_config.get_guardrails_enabled", lambda: True)
        monkeypatch.setattr("app.instance_config.get_guardrails_llm_provider_ready", lambda: False)

        assert store_api.release_deferred_review("e1", object()) is False
        assert subs.status == "pending_llm"
        assert scheduled == []

    def test_a_missing_bundle_does_not_silently_clear_the_deferral(self, monkeypatch, tmp_path):
        """If the bundle is gone the review cannot run, so the status must NOT
        move — clearing it would look reviewed while nothing had been."""
        from app.api import store as store_api
        from src.repositories.store_submissions import UNPUBLISHED_SUBMISSION_STATUS

        class _Subs:
            def __init__(self):
                self.status = UNPUBLISHED_SUBMISSION_STATUS

            def latest_for_entity(self, _eid):
                return {"id": "sub-1", "status": self.status}

            def update_status(self, _sid, *, status, expected_status=None):
                if expected_status is not None and self.status != expected_status:
                    return False
                self.status = status
                return True

        subs = _Subs()
        monkeypatch.setattr(store_api, "store_submissions_repo", lambda: subs)
        monkeypatch.setattr(store_api, "_plugin_dir", lambda _eid: tmp_path / "gone")
        monkeypatch.setattr("app.instance_config.get_guardrails_enabled", lambda: True)

        assert store_api.release_deferred_review("e1", object()) is False
        assert subs.status == UNPUBLISHED_SUBMISSION_STATUS

    def test_the_sharing_route_calls_it_when_an_item_stops_being_private(self, client, monkeypatch):
        """The wiring, end to end: the release must be reached from the real
        route, not merely exist."""
        import app.api.store as store_api

        called: list = []
        monkeypatch.setattr(store_api, "release_deferred_review", lambda eid, bg: called.append(eid))

        _, admin = _user(client, "defer-wire@x.com", admin=True)
        eid = _private_entity(client, admin)
        _user(client, "defer-wire-member@x.com")
        gid = _group_with(client, admin, "defer-wire-member@x.com", name="defer-wire-readers")
        r = client.put(f"/api/sharing/store_entity/{eid}", cookies=admin, json={"group_ids": [gid]})
        assert r.status_code in (200, 202), r.text
        assert called == [eid], "sharing a store entity must release its deferred review"

    def test_it_is_not_called_when_sharing_is_turned_off(self, client, monkeypatch):
        import app.api.store as store_api

        called: list = []
        monkeypatch.setattr(store_api, "release_deferred_review", lambda eid, bg: called.append(eid))

        _, admin = _user(client, "defer-off@x.com", admin=True)
        eid = _private_entity(client, admin)
        r = client.put(f"/api/sharing/store_entity/{eid}", cookies=admin, json={"group_ids": []})
        assert r.status_code in (200, 202), r.text
        assert called == [], "going back to private must not queue a review"

    def test_only_one_of_two_concurrent_releases_queues_the_review(self, monkeypatch, tmp_path):
        """Two tabs sharing the same item at once both read `unpublished`.
        Exactly one may win the transition — the provider call, and everything
        downstream of it, must not happen twice (Devin Review on #2434)."""
        from app.api import store as store_api
        from src.repositories.store_submissions import UNPUBLISHED_SUBMISSION_STATUS

        scheduled: list = []
        bundle = tmp_path / "bundle"
        bundle.mkdir()

        class _Subs:
            """A real compare-and-set, the way both repositories implement it."""

            def __init__(self):
                self.status = UNPUBLISHED_SUBMISSION_STATUS

            def latest_for_entity(self, _eid):
                return {"id": "sub-1", "status": self.status}

            def update_status(self, _sid, *, status, expected_status=None):
                if expected_status is not None and self.status != expected_status:
                    return False
                self.status = status
                return True

        subs = _Subs()
        monkeypatch.setattr(store_api, "store_submissions_repo", lambda: subs)
        monkeypatch.setattr(store_api, "_plugin_dir", lambda _eid: bundle)
        monkeypatch.setattr(store_api, "_schedule_llm_review", lambda bg, sid, d: scheduled.append(sid))
        monkeypatch.setattr("app.instance_config.get_guardrails_enabled", lambda: True)
        monkeypatch.setattr("app.instance_config.get_guardrails_llm_provider_ready", lambda: True)

        first = store_api.release_deferred_review("e1", object())
        second = store_api.release_deferred_review("e1", object())

        assert [first, second] == [True, False], "the second caller must find the transition taken"
        assert scheduled == ["sub-1"], f"the review must be queued exactly once, got {scheduled}"

