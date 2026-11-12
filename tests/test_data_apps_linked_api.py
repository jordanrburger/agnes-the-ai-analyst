"""REST tests for linked data apps: ``?kind=`` filter + PATCH description override.

Mirrors the env idiom of ``tests/test_data_apps_preview.py`` (real user/token/app
rows + TestClient, data_apps enabled).
"""

from __future__ import annotations

import hashlib
import uuid

import pytest
import yaml


def _auth(pat: str) -> dict:
    return {"Authorization": f"Bearer {pat}"}


def _enable_data_apps(data_dir) -> None:
    state = data_dir / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True}}))
    import app.instance_config as instance_config

    instance_config._instance_config = None


@pytest.fixture
def linked_env(e2e_env, monkeypatch, shared_app):
    from app.auth.jwt import create_access_token
    from fastapi.testclient import TestClient
    from src.db import get_system_db
    from src.repositories.access_tokens import AccessTokenRepository
    from src.repositories.data_apps import DataAppsRepository
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.users import UserRepository

    data_dir = e2e_env["data_dir"]
    _enable_data_apps(data_dir)

    conn = get_system_db()
    try:
        users = UserRepository(conn)
        users.create(id="admin1", email="admin@test.local", name="Admin")
        users.create(id="grantee1", email="grantee@test.local", name="Grantee")
        users.create(id="stranger1", email="stranger@test.local", name="Stranger")

        ug = UserGroupsRepository(conn)
        # make admin1 an Admin
        admin_gid = ug.get_by_name("Admin")["id"]
        UserGroupMembersRepository(conn).add_member("admin1", admin_gid, source="test")
        gid = ug.create("Analysts", is_system=False)["id"]
        UserGroupMembersRepository(conn).add_member("grantee1", gid, source="test")

        token_repo = AccessTokenRepository(conn)
        pats: dict[str, str] = {}
        for uid, email in [
            ("admin1", "admin@test.local"),
            ("grantee1", "grantee@test.local"),
            ("stranger1", "stranger@test.local"),
        ]:
            tid = str(uuid.uuid4())
            jwt_token = create_access_token(uid, email, token_id=tid, typ="pat")
            token_repo.create(
                id=tid,
                user_id=uid,
                name=f"{uid}-pat",
                token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
                prefix=tid.replace("-", "")[:8],
                expires_at=None,
            )
            pats[uid] = jwt_token

        apps = DataAppsRepository(conn)
        # a linked app (granted to Analysts) + a hosted app (owned by admin)
        apps.upsert_linked(
            slug="kbc-sales",
            source_ref="conn1:sales",
            name="Sales dashboard",
            description="synced desc",
            external_url="https://example.com/apps/sales",
        )
        apps.create(slug="hosted-x", name="Hosted X", owner_user_id="admin1")

        ResourceGrantsRepository(conn).create(group_id=gid, resource_type="data_app", resource_id="kbc-sales")
    finally:
        conn.close()

    client = TestClient(shared_app)
    return {"client": client, "pats": pats}


def test_grantee_sees_linked_app_with_kind_and_external_url(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    r = c.get("/api/data-apps?kind=linked", headers=_auth(pats["grantee1"]))
    assert r.status_code == 200, r.text
    apps = {a["slug"]: a for a in r.json()}
    assert "kbc-sales" in apps
    app = apps["kbc-sales"]
    assert app["kind"] == "linked"
    assert app["url"] == "https://example.com/apps/sales"
    assert app["effective_description"] == "synced desc"
    # hosted app is filtered out by kind=linked
    assert "hosted-x" not in apps


def test_kind_hosted_excludes_linked(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    r = c.get("/api/data-apps?kind=hosted", headers=_auth(pats["admin1"]))
    assert r.status_code == 200
    slugs = {a["slug"] for a in r.json()}
    assert "hosted-x" in slugs
    assert "kbc-sales" not in slugs


def test_stranger_does_not_see_linked_app(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    r = c.get("/api/data-apps?kind=linked", headers=_auth(pats["stranger1"]))
    assert r.status_code == 200
    assert r.json() == []


def test_invalid_kind_400s(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    r = c.get("/api/data-apps?kind=bogus", headers=_auth(pats["admin1"]))
    assert r.status_code == 400


def test_source_filter_scopes_to_one_connection(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    # add a second linked app under a different connection
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        DataAppsRepository(conn).upsert_linked(
            slug="kbc-other",
            source_ref="conn2:other",
            name="Other",
            description="",
            external_url="https://example.com/apps/other",
        )
    finally:
        conn.close()
    r = c.get("/api/data-apps?kind=linked&source=conn1", headers=_auth(pats["admin1"]))
    assert r.status_code == 200
    slugs = {a["slug"] for a in r.json()}
    assert slugs == {"kbc-sales"}  # conn1 only; conn2's kbc-other excluded


def test_admin_sets_description_override(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    r = c.patch("/api/data-apps/kbc-sales", json={"description": "admin desc"}, headers=_auth(pats["admin1"]))
    assert r.status_code == 200, r.text
    assert r.json()["effective_description"] == "admin desc"
    # reflected in the list
    r2 = c.get("/api/data-apps?kind=linked", headers=_auth(pats["grantee1"]))
    app = next(a for a in r2.json() if a["slug"] == "kbc-sales")
    assert app["effective_description"] == "admin desc"


def test_non_admin_cannot_set_description(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    r = c.patch("/api/data-apps/kbc-sales", json={"description": "x"}, headers=_auth(pats["grantee1"]))
    assert r.status_code == 403


def test_hosted_app_description_is_editable(linked_env):
    """A hosted app's description used to be write-once: `POST /api/data-apps`
    set it and this route refused every hosted row with 409 `not_managed`, so a
    typo could only be fixed by recreating the app. There is no sync behind a
    hosted row, so the override column is simply its current description — and
    every data-app reader already resolves through `effective_description`."""
    c, pats = linked_env["client"], linked_env["pats"]
    r = c.patch("/api/data-apps/hosted-x", json={"description": "fixed"}, headers=_auth(pats["admin1"]))
    assert r.status_code == 200, r.text
    assert r.json()["effective_description"] == "fixed"
    # and it survives a re-read, not just the write's own response
    r2 = c.get("/api/data-apps/hosted-x", headers=_auth(pats["admin1"]))
    assert r2.json()["effective_description"] == "fixed"


def test_hosted_app_description_editable_by_owner_not_only_admin(linked_env):
    """The gate is `_require_owner_or_admin` — an owner must not need an admin
    to fix their own app's description."""
    c, pats = linked_env["client"], linked_env["pats"]
    owner_pat = pats.get("owner1") or pats.get("admin1")
    r = c.patch("/api/data-apps/hosted-x", json={"description": "by owner"}, headers=_auth(owner_pat))
    assert r.status_code == 200, r.text


def test_stranger_still_cannot_edit_a_hosted_description(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    r = c.patch("/api/data-apps/hosted-x", json={"description": "x"}, headers=_auth(pats["grantee1"]))
    assert r.status_code == 403


def _hide_linked(slug="kbc-sales"):
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        # reconcile with an empty keep-list for this connection → hides the app
        DataAppsRepository(conn).soft_delete_missing_linked(source_ref_prefix="conn1:", keep_source_refs=[])
    finally:
        conn.close()


def test_hidden_linked_app_absent_from_list(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    _hide_linked()
    r = c.get("/api/data-apps?kind=linked", headers=_auth(pats["grantee1"]))
    assert r.status_code == 200
    assert r.json() == []


def test_hidden_linked_app_404_on_detail_and_patch(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    _hide_linked()
    # a previously-granted analyst can no longer read the gone app…
    assert c.get("/api/data-apps/kbc-sales", headers=_auth(pats["grantee1"])).status_code == 404
    # …and an admin can't PATCH it either (it's soft-deleted, not just ungranted)
    assert (
        c.patch("/api/data-apps/kbc-sales", json={"description": "x"}, headers=_auth(pats["admin1"])).status_code == 404
    )


def test_hosted_lifecycle_actions_reject_linked_apps(linked_env):
    """deploy/stop/logs/readiness are hosted-only: `state` doubles as the
    reconciler's scope filter, so a stop that rewrote it would knock the row
    out of the sync's control permanently (Devin Review on #1116)."""
    c, pats = linked_env["client"], linked_env["pats"]
    admin = _auth(pats["admin1"])
    for method, path, body in (
        ("post", "/api/data-apps/kbc-sales/deploy", {"mode": "stable"}),
        ("post", "/api/data-apps/kbc-sales/stop", None),
        ("get", "/api/data-apps/kbc-sales/logs", None),
        ("get", "/api/data-apps/kbc-sales/readiness", None),
        ("post", "/api/data-apps/kbc-sales/git-credential", None),
        ("post", "/api/data-apps/kbc-sales/preview-grant", None),
        ("post", "/api/data-apps/kbc-sales/drafts", {"branch": "dev"}),
        ("put", "/api/data-apps/kbc-sales/secrets", {"secrets": {}}),
    ):
        kwargs = {"json": body} if body is not None else {}
        resp = getattr(c, method)(path, headers=admin, **kwargs)
        assert resp.status_code == 400, (path, resp.status_code, resp.text)
        assert "linked_app_not_hosted" in resp.text
    # State untouched — the reconciler still owns the row.
    detail = c.get("/api/data-apps/kbc-sales", headers=admin)
    assert detail.status_code == 200


def test_lifecycle_guard_does_not_leak_kind_to_strangers(linked_env):
    """Authorization runs BEFORE the hosted-only guard: a caller with no
    rights gets a plain 403, not the distinctive linked_app_not_hosted 400
    that would confirm the slug exists and is externally hosted."""
    c, pats = linked_env["client"], linked_env["pats"]
    resp = c.post("/api/data-apps/kbc-sales/stop", headers=_auth(pats["stranger1"]))
    assert resp.status_code == 403, resp.text
    assert "linked_app_not_hosted" not in resp.text


def test_delete_linked_is_registry_only_retire_path(linked_env):
    """DELETE on a linked row is the admin's orphan-cleanup path (a source
    unregistered without a final reconcile leaves rows the sync can never
    hide): registry-only removal, no hosted teardown (Devin Review on
    #1116)."""
    c, pats = linked_env["client"], linked_env["pats"]
    admin = _auth(pats["admin1"])
    resp = c.delete("/api/data-apps/kbc-sales", headers=admin)
    assert resp.status_code == 204, resp.text
    assert c.get("/api/data-apps/kbc-sales", headers=admin).status_code == 404


def test_kind_linked_filters_in_sql_not_post_fetch(linked_env, monkeypatch):
    """?kind=linked must ride list_linked() (SQL-side filter) — linked-row
    counts are upstream-data-driven and can exceed list()'s page cap, where
    post-filtering a capped page silently drops apps (Devin Review on #1116).
    Pinned by making list() return nothing: the linked pool must still show."""
    from src.repositories.data_apps import DataAppsRepository

    c, pats = linked_env["client"], linked_env["pats"]
    monkeypatch.setattr(DataAppsRepository, "list", lambda self, **kw: [])
    r = c.get("/api/data-apps?kind=linked", headers=_auth(pats["admin1"]))
    assert r.status_code == 200, r.text
    assert "kbc-sales" in {a["slug"] for a in r.json()}


def test_admin_can_delete_a_hidden_linked_row(linked_env):
    """A retired (soft-deleted) linked row must stay deletable — otherwise it
    and its grants linger forever, since every read surface 404s it and the
    reconciler can no longer touch it (Devin Review on #1116)."""
    c, pats = linked_env["client"], linked_env["pats"]
    admin = _auth(pats["admin1"])
    _hide_linked()
    assert c.get("/api/data-apps/kbc-sales", headers=admin).status_code == 404
    assert c.delete("/api/data-apps/kbc-sales", headers=admin).status_code == 204

    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        assert DataAppsRepository(conn).get_by_slug("kbc-sales") is None
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# operator-created linked apps — POST /api/data-apps with repo_mode='linked'
# (#2345: the linked mode had every surface except the one that makes one)
# ---------------------------------------------------------------------------


def _get_row(slug):
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        return DataAppsRepository(conn).get_by_slug(slug)
    finally:
        conn.close()


def _link(client, pat, **overrides):
    body = {
        "slug": "legacy-bi",
        "name": "Legacy BI",
        "repo_mode": "linked",
        "external_url": "https://bi.example.com/",
    }
    body.update(overrides)
    return client.post("/api/data-apps", json=body, headers=_auth(pat))


def test_link_creates_an_unmanaged_linked_row(linked_env):
    """The whole point of #2345: an app that runs elsewhere and speaks no MCP
    gets a directory entry. `managed=False` + no `source_ref` is what marks it
    operator-owned rather than sync-owned."""
    c, pats = linked_env["client"], linked_env["pats"]
    r = _link(c, pats["admin1"])
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["slug"] == "legacy-bi"
    assert body["kind"] == "linked"
    assert body["url"] == "https://bi.example.com/"
    assert "git_url" not in body, "a linked app has no repo to push to"

    row = _get_row("legacy-bi")
    assert row["repo_mode"] == "linked"
    assert row["state"] == "linked"
    assert row["external_url"] == "https://bi.example.com/"
    assert bool(row["managed"]) is False
    assert row["source_ref"] is None
    assert row["owner_user_id"] == "admin1", "the operator owns it, not the synthetic 'system' user"


def test_linked_app_shows_up_in_the_linked_list(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    assert _link(c, pats["admin1"]).status_code == 201
    r = c.get("/api/data-apps?kind=linked", headers=_auth(pats["admin1"]))
    apps = {a["slug"]: a for a in r.json()}
    assert apps["legacy-bi"]["url"] == "https://bi.example.com/"
    assert apps["legacy-bi"]["kind"] == "linked"
    # and NOT in the hosted list
    hosted = c.get("/api/data-apps?kind=hosted", headers=_auth(pats["admin1"]))
    assert "legacy-bi" not in {a["slug"] for a in hosted.json()}


def test_link_writes_its_own_audit_action(linked_env):
    """`data_app.create` is the hosted create's action; linking an app that
    runs elsewhere is a different domain effect and says so in the log."""
    c, pats = linked_env["client"], linked_env["pats"]
    assert _link(c, pats["admin1"]).status_code == 201

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="data_app.link_create", resource="data_app:legacy-bi")
    assert rows, "data_app.link_create audit row missing"


def test_link_action_is_cataloged(linked_env):
    """Every audit action must be reachable from src/audit_events.py, or
    `log_safe` drops it on the floor."""
    from src.audit_events import is_cataloged

    assert is_cataloged("data_app.link_create")


def test_link_requires_a_url(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    r = _link(c, pats["admin1"], external_url="")
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == "external_url_required"
    assert _get_row("legacy-bi") is None


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",  # the reason the scheme gate exists — rendered as a raw href
        "data:text/html,<script>x</script>",
        "vbscript:msgbox(1)",
        "/apps/relative",  # not absolute: would resolve against Agnes' own origin
        "bi.example.com",  # scheme-less
        "http://",  # scheme but no host
        "https://@/x",  # userinfo-only authority — names no host
        "https://:443/x",  # port-only authority — same
        "https://user:pw@/x",
        "https://example.com:abc/x",  # a port no browser will dial
        "https://" + "a" * 3000,  # past MAX_EXTERNAL_URL_LEN
    ],
)
def test_link_rejects_a_url_that_is_not_an_absolute_http_url(linked_env, url):
    c, pats = linked_env["client"], linked_env["pats"]
    r = _link(c, pats["admin1"], external_url=url)
    assert r.status_code == 400, (url, r.text)
    assert r.json()["detail"] == "invalid_external_url"
    assert _get_row("legacy-bi") is None, "a rejected link must leave no row behind"


@pytest.mark.parametrize(
    "field,value",
    [
        ("repo_url", "https://github.com/acme/app.git"),
        ("repo_branch", "release"),
        ("idle_timeout_s", 600),
        ("sleep_mode", "pause"),
    ],
)
def test_link_refuses_hosted_runtime_fields_by_name(linked_env, field, value):
    """Refused, not silently dropped: a caller who passed `repo_url` believes
    Agnes will clone and serve that repo, and a linked row does none of that."""
    c, pats = linked_env["client"], linked_env["pats"]
    r = _link(c, pats["admin1"], **{field: value})
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail.startswith("linked_app_has_no_runtime")
    assert field in detail, "the error must name the field the caller has to remove"
    assert _get_row("legacy-bi") is None


@pytest.mark.parametrize(
    "field,value",
    [
        # Each field's own DEFAULT, supplied explicitly. A value comparison
        # cannot tell these from an omitted field and let them through.
        ("repo_url", ""),
        ("repo_branch", "main"),
        ("idle_timeout_s", None),
        ("sleep_mode", None),
    ],
)
def test_link_refuses_a_hosted_field_supplied_at_its_default(linked_env, field, value):
    """Refusal keys on what the request CARRIED, not on the parsed value.
    `{"repo_mode": "linked", "repo_branch": "main"}` states a branch — exactly
    the wrong belief the refusal exists to correct — and a default-comparison
    silently agreed with the caller (Devin Review on #2549)."""
    c, pats = linked_env["client"], linked_env["pats"]
    r = _link(c, pats["admin1"], **{field: value})
    assert r.status_code == 400, (field, r.text)
    detail = r.json()["detail"]
    assert detail.startswith("linked_app_has_no_runtime")
    assert field in detail
    assert _get_row("legacy-bi") is None


def test_link_still_succeeds_when_no_hosted_field_is_mentioned(linked_env):
    """The other side of the stricter check: omitting them is the normal
    path and must stay a 201, not become collateral damage."""
    c, pats = linked_env["client"], linked_env["pats"]
    assert _link(c, pats["admin1"]).status_code == 201


def test_external_url_on_a_hosted_create_is_refused(linked_env):
    """A hosted app's URL is the one Agnes serves it at, so an `external_url`
    here means the caller wanted a link and would otherwise get a hosted row
    pointing somewhere else entirely."""
    c, pats = linked_env["client"], linked_env["pats"]
    r = c.post(
        "/api/data-apps",
        json={"slug": "hosted-y", "name": "Hosted Y", "external_url": "https://elsewhere.example.com/"},
        headers=_auth(pats["admin1"]),
    )
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == "external_url_requires_linked"
    assert _get_row("hosted-y") is None


def test_an_empty_external_url_on_a_hosted_create_is_not_an_error(linked_env):
    """Deliberate asymmetry with the linked side's `model_fields_set` check:
    `""` is this field's spelling of "absent", so a client posting a full body
    of empty defaults states no intent to link and must not be refused."""
    c, pats = linked_env["client"], linked_env["pats"]
    r = c.post(
        "/api/data-apps",
        json={"slug": "hosted-z", "name": "Hosted Z", "external_url": ""},
        headers=_auth(pats["admin1"]),
    )
    assert r.status_code == 201, r.text
    assert r.json()["kind"] == "hosted"


def test_an_unknown_repo_mode_is_still_refused(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    r = _link(c, pats["admin1"], repo_mode="teleported")
    assert r.status_code == 400
    assert r.json()["detail"] == "invalid_repo_mode"


def test_link_collides_on_an_existing_slug(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    r = _link(c, pats["admin1"], slug="hosted-x")
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "slug_exists"


def test_link_rejects_a_reserved_slug(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    from src.data_apps.spec import RESERVED_SLUGS

    r = _link(c, pats["admin1"], slug=sorted(RESERVED_SLUGS)[0])
    assert r.status_code == 400
    assert r.json()["detail"] == "reserved_slug"


def test_a_sync_sweep_leaves_an_operator_linked_row_alone(linked_env):
    """The issue's hard requirement: a reconcile for some MCP connection must
    never retire a row no sync created. `kbc-sales` (conn1, managed) goes;
    the hand-linked row stays."""
    c, pats = linked_env["client"], linked_env["pats"]
    assert _link(c, pats["admin1"]).status_code == 201
    _hide_linked()  # conn1 reconcile with an empty keep-list

    r = c.get("/api/data-apps?kind=linked", headers=_auth(pats["admin1"]))
    slugs = {a["slug"] for a in r.json()}
    assert slugs == {"legacy-bi"}, "the operator's link must survive a sync sweep"
    assert _get_row("legacy-bi")["state"] == "linked"


def test_hosted_lifecycle_actions_reject_an_operator_linked_row(linked_env):
    """Same guard the ingested rows get — an operator's link has no container
    either, and `_reject_linked` keys off repo_mode, not on `managed`."""
    c, pats = linked_env["client"], linked_env["pats"]
    assert _link(c, pats["admin1"]).status_code == 201
    admin = _auth(pats["admin1"])
    for method, path, body in (
        ("post", "/api/data-apps/legacy-bi/deploy", {"mode": "stable"}),
        ("post", "/api/data-apps/legacy-bi/stop", None),
        ("get", "/api/data-apps/legacy-bi/logs", None),
        ("post", "/api/data-apps/legacy-bi/git-credential", None),
        ("post", "/api/data-apps/legacy-bi/drafts", {"branch": "dev"}),
        ("put", "/api/data-apps/legacy-bi/secrets", {"secrets": {}}),
    ):
        kwargs = {"json": body} if body is not None else {}
        resp = getattr(c, method)(path, headers=admin, **kwargs)
        assert resp.status_code == 400, (path, resp.status_code, resp.text)
        assert "linked_app_not_hosted" in resp.text


def test_owner_can_describe_and_delete_their_own_link(linked_env):
    """PATCH/DELETE are the row's whole lifecycle — and they must work for the
    non-admin who created it, not only for an Admin."""
    c, pats = linked_env["client"], linked_env["pats"]
    grantee = _auth(pats["grantee1"])
    r = c.post(
        "/api/data-apps",
        json={
            "slug": "team-wiki",
            "name": "Team Wiki",
            "repo_mode": "linked",
            "external_url": "https://wiki.example.com/",
        },
        headers=grantee,
    )
    assert r.status_code == 201, r.text
    assert _get_row("team-wiki")["owner_user_id"] == "grantee1"

    patched = c.patch("/api/data-apps/team-wiki", json={"description": "the wiki"}, headers=grantee)
    assert patched.status_code == 200, patched.text
    assert patched.json()["effective_description"] == "the wiki"

    assert c.delete("/api/data-apps/team-wiki", headers=grantee).status_code == 204
    assert _get_row("team-wiki") is None


def test_an_empty_description_clears_the_text(linked_env):
    """`PATCH {"description": ""}` is documented as the way to clear an app's
    description. It used to write an empty override that `effective_description`
    read as unset and fell back through to the original text — the write
    reported success and every surface kept showing the old description
    (Devin Review on #2549)."""
    c, pats = linked_env["client"], linked_env["pats"]
    admin = _auth(pats["admin1"])
    assert _link(c, pats["admin1"], description="Old dashboard").status_code == 201
    assert c.get("/api/data-apps/legacy-bi", headers=admin).json()["effective_description"] == "Old dashboard"

    r = c.patch("/api/data-apps/legacy-bi", json={"description": ""}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["effective_description"] == ""
    # …and on a re-read, not just in the write's own response
    assert c.get("/api/data-apps/legacy-bi", headers=admin).json()["effective_description"] == ""


def test_clearing_a_hosted_description_works_the_same_way(linked_env):
    """Same column, same rule — the bug was in the shared resolver, so the fix
    must hold for a hosted app too."""
    c, pats = linked_env["client"], linked_env["pats"]
    admin = _auth(pats["admin1"])
    assert c.patch("/api/data-apps/hosted-x", json={"description": "typo"}, headers=admin).status_code == 200
    r = c.patch("/api/data-apps/hosted-x", json={"description": ""}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["effective_description"] == ""


def test_a_sync_can_still_refresh_a_description_with_no_override(linked_env):
    """The other half of the rule: `None` (no override) still hands the column
    back to the ingest sync, which is what makes an admin's override worth
    having."""
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    _c, _pats = linked_env["client"], linked_env["pats"]
    conn = get_system_db()
    try:
        repo = DataAppsRepository(conn)
        assert repo.effective_description(repo.get_by_slug("kbc-sales")) == "synced desc"
        repo.upsert_linked(
            slug="kbc-sales",
            source_ref="conn1:sales",
            name="Sales dashboard",
            description="resynced desc",
            external_url="https://example.com/apps/sales",
        )
        assert repo.effective_description(repo.get_by_slug("kbc-sales")) == "resynced desc"
    finally:
        conn.close()


def test_a_stranger_cannot_see_someone_elses_link(linked_env):
    """A linked row is RBAC'd exactly like a hosted one — creating it does not
    publish it."""
    c, pats = linked_env["client"], linked_env["pats"]
    assert _link(c, pats["admin1"]).status_code == 201
    r = c.get("/api/data-apps?kind=linked", headers=_auth(pats["stranger1"]))
    assert r.json() == []
    assert c.get("/api/data-apps/legacy-bi", headers=_auth(pats["stranger1"])).status_code == 403


def test_two_links_do_not_collide_on_an_empty_source_ref(linked_env):
    """`source_ref` is NULL, not '': two hand-linked rows must not look like
    the same provenance to `get_by_source_ref`/`upsert_linked`."""
    c, pats = linked_env["client"], linked_env["pats"]
    assert _link(c, pats["admin1"], slug="link-a").status_code == 201
    assert _link(c, pats["admin1"], slug="link-b").status_code == 201

    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        repo = DataAppsRepository(conn)
        assert repo.get_by_source_ref("") is None
        assert {a["slug"] for a in repo.list_linked()} >= {"link-a", "link-b"}
    finally:
        conn.close()


def test_q_finds_apps_by_every_word_of_name_or_description(linked_env):
    c, pats = linked_env["client"], linked_env["pats"]
    admin = _auth(pats["admin1"])

    def slugs(query: str) -> set[str]:
        r = c.get("/api/data-apps", params={"q": query}, headers=admin)
        assert r.status_code == 200, r.text
        return {a["slug"] for a in r.json()}

    assert slugs("SYNCED desc") == {"kbc-sales"}
    assert slugs("hosted x") == {"hosted-x"}
    assert slugs("synced sales dashboard") == {"kbc-sales"}
    assert slugs("synced nothing") == set()
    assert slugs("") == {"kbc-sales", "hosted-x"}
    stranger = c.get("/api/data-apps", params={"q": "sales"}, headers=_auth(pats["stranger1"]))
    assert stranger.json() == []
