"""HTTP round-trip for `data_package_ids` (issue #2554):

- The serializer (`GET /api/data-apps/{slug}`) returns the declared IDs only
  — never expanded into package names/descriptions.
- `PATCH /api/data-apps/{slug}` writes `data_package_ids` for a LINKED app
  only; a hosted app refuses (its declaration comes from the deploy hook).
- `PUT /api/sharing/data_app/{slug}` refuses an unconfirmed BROAD share on
  an app with declared packages still in `owner` data identity, and accepts
  it once `confirm_broad_share: true` is set or the app is in `viewer` mode.

The column is Postgres-only (A3 ratchet, revision 0123): the PG half proves
the write/read/guardrail; the DuckDB half proves the typed 501 on write and
that read always answers `[]` (never a 500, never a partial read).
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _client(backend, tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    monkeypatch.setenv("AGNES_VAULT_KEY", "Z3Vlc3Mtd2hhdC10aGlzLWlzLWEtZmVybmV0LWtleS0wMDE=")
    client, admin_token = build_seeded_client(backend, tmp_path, monkeypatch, pg_engine)

    import yaml

    from app import instance_config

    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True}}))
    instance_config._instance_config = None
    return client, admin_token


def _owner():
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")

    # Changing `data_identity` redeploys, so it needs the authoring
    # capability on top of ownership (TEAG-138).
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    _authors = user_groups_repo().create(name="App authors", description="test")
    user_group_members_repo().add_member("owner1", _authors["id"], source="system_seed")
    resource_grants_repo().create(
        group_id=_authors["id"],
        resource_type="data_app_authoring",
        resource_id="data_app_authoring",
    )
    return create_access_token("owner1", "owner@test.com"), create_access_token("stranger1", "stranger@test.com")


def _group_with_member(user_id: str, group_name: str) -> str:
    from src.repositories import user_group_members_repo, user_groups_repo

    groups = user_groups_repo()
    grp = groups.get_by_name(group_name) or groups.create(name=group_name, description="test", created_by="test")
    members = user_group_members_repo()
    if not members.has_membership(user_id, grp["id"]):
        members.add_member(user_id, grp["id"], source="admin", added_by="test")
    return grp["id"]


def _create_package(slug: str) -> str:
    """A real ``data_packages`` row — required for a ``resource_grants`` row
    on ``resource_type='data_package'`` to satisfy the FK (unlike
    ``data_apps.data_package_ids``, which stores bare ids with no FK)."""
    from src.repositories import data_packages_repo

    return data_packages_repo().create(
        name=slug,
        slug=slug,
        description=None,
        icon=None,
        color=None,
        created_by="test",
    )


# ---------------------------------------------------------------------------
# Postgres — write path, serializer, guardrail
# ---------------------------------------------------------------------------


def test_serializer_returns_ids_only_never_expanded(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="pkg-app", name="Pkg App", owner_user_id="owner1", repo_mode="linked")
    data_apps_repo().set_data_package_ids("pkg-app", ["pkg_aaa111111111"])

    r = client.get("/api/data-apps/pkg-app", headers=_auth(owner_token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["data_package_ids"] == ["pkg_aaa111111111"]
    # Never expanded: no package name/description/table leaked here.
    assert "data_packages" not in body
    for forbidden in ("package_name", "package_description", "package_tables"):
        assert forbidden not in body


def test_patch_sets_data_package_ids_on_a_linked_app(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, stranger_token = _owner()
    pkg_aaa = _create_package("patch-sets-data-pack-a")
    pkg_bbb = _create_package("patch-sets-data-pack-b")
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="linked-pkg", name="Linked", owner_user_id="owner1", repo_mode="linked")

    r = client.patch(
        "/api/data-apps/linked-pkg", json={"data_package_ids": [pkg_aaa, pkg_bbb]}, headers=_auth(owner_token)
    )
    assert r.status_code == 200, r.text
    assert r.json()["data_package_ids"] == [pkg_aaa, pkg_bbb]

    r = client.get("/api/data-apps/linked-pkg", headers=_auth(owner_token))
    assert r.json()["data_package_ids"] == [pkg_aaa, pkg_bbb]

    # A stranger is refused, and nothing changes.
    r = client.patch("/api/data-apps/linked-pkg", json={"data_package_ids": []}, headers=_auth(stranger_token))
    assert r.status_code == 403
    assert client.get("/api/data-apps/linked-pkg", headers=_auth(owner_token)).json()["data_package_ids"] == [
        pkg_aaa,
        pkg_bbb,
    ]


def test_patch_refuses_on_a_hosted_app(tmp_path, monkeypatch, pg_engine):
    """A hosted app declares this via its own repo's agnes-config/tables.json
    at deploy time — a PATCH here would just be overwritten by the next
    deploy, so it's refused rather than silently accepted."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="hosted-pkg", name="Hosted", owner_user_id="owner1")

    r = client.patch("/api/data-apps/hosted-pkg", json={"data_package_ids": ["pkg_aaa"]}, headers=_auth(owner_token))
    assert r.status_code == 400
    assert r.json()["detail"] == "hosted_app_data_package_ids_via_deploy"


def test_broad_share_needs_confirmation_when_owner_mode_and_packages_declared(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="share-pkg", name="Share Pkg", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("share-pkg", ["pkg_aaa"])
    gid = _group_with_member("owner1", "share-pkg-grp")

    r = client.put("/api/sharing/data_app/share-pkg", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "broad_share_needs_confirmation"
    assert detail["data_package_ids"] == ["pkg_aaa"]

    # Sharing must not have applied.
    state = client.get("/api/sharing/data_app/share-pkg", headers=_auth(owner_token)).json()
    assert state["visibility"] == "private"

    # Confirmed: it goes through.
    r = client.put(
        "/api/sharing/data_app/share-pkg",
        json={"group_ids": [gid], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["visibility"] == "shared"


def test_broad_share_needs_no_confirmation_in_viewer_mode(tmp_path, monkeypatch, pg_engine):
    """Viewer mode clears the OWNER-mode masking check on its own — this
    recipient also holds a grant on the declared package, so the separate
    missing-grant check (phase 4, tested below) does not fire either."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo, resource_grants_repo

    pkg_id = _create_package("share-pkg-viewer-pkg")
    data_apps_repo().create(slug="share-pkg-viewer", name="Share Pkg Viewer", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("share-pkg-viewer", [pkg_id])
    data_apps_repo().set_data_identity("share-pkg-viewer", "viewer")
    gid = _group_with_member("owner1", "share-pkg-viewer-grp")
    resource_grants_repo().create(group_id=gid, resource_type="data_package", resource_id=pkg_id)

    r = client.put("/api/sharing/data_app/share-pkg-viewer", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text


def test_narrowing_or_privatizing_never_needs_confirmation(tmp_path, monkeypatch, pg_engine):
    """Sharing to nobody (private) is never the risky direction."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="share-pkg-private", name="Share Pkg Private", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("share-pkg-private", ["pkg_aaa"])

    r = client.put("/api/sharing/data_app/share-pkg-private", json={"group_ids": []}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text
    assert r.json()["visibility"] == "private"


def test_no_packages_declared_needs_no_confirmation(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="share-no-pkg", name="Share No Pkg", owner_user_id="owner1")
    gid = _group_with_member("owner1", "share-no-pkg-grp")

    r = client.put("/api/sharing/data_app/share-no-pkg", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# Phase 4 (issue #2554) — a SECOND, independent check: regardless of
# data_identity, does the recipient group already hold a grant on every data
# package the app declares? A missing grant means the recipient has no
# standing to reach that data through this app at all, which is a different
# question from the owner-mode masking risk above and can fire on its own or
# alongside it.
# ---------------------------------------------------------------------------


def test_broad_share_needs_confirmation_when_recipient_lacks_package_grant(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    # viewer mode — so this is independent of the owner-mode masking check.
    pkg_id = _create_package("share-missing-grant-pkg")
    data_apps_repo().create(slug="share-missing-grant", name="Share Missing Grant", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("share-missing-grant", [pkg_id])
    data_apps_repo().set_data_identity("share-missing-grant", "viewer")
    gid = _group_with_member("owner1", "share-missing-grant-grp")

    r = client.put("/api/sharing/data_app/share-missing-grant", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "recipient_missing_package_grant"
    assert detail["missing_package_grants"] == {pkg_id: [gid]}

    # Sharing must not have applied.
    state = client.get("/api/sharing/data_app/share-missing-grant", headers=_auth(owner_token)).json()
    assert state["visibility"] == "private"

    # Confirmed: it goes through anyway.
    r = client.put(
        "/api/sharing/data_app/share-missing-grant",
        json={"group_ids": [gid], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["visibility"] == "shared"


def test_broad_share_succeeds_when_recipient_already_has_package_grant(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo, resource_grants_repo

    pkg_id = _create_package("share-has-grant-pkg")
    data_apps_repo().create(slug="share-has-grant", name="Share Has Grant", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("share-has-grant", [pkg_id])
    data_apps_repo().set_data_identity("share-has-grant", "viewer")
    gid = _group_with_member("owner1", "share-has-grant-grp")
    resource_grants_repo().create(group_id=gid, resource_type="data_package", resource_id=pkg_id)

    r = client.put("/api/sharing/data_app/share-has-grant", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text
    assert r.json()["visibility"] == "shared"


def test_broad_share_names_only_the_missing_package_among_several(tmp_path, monkeypatch, pg_engine):
    """The group has a grant on one declared package but not the other — the
    409 must name only the missing one."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo, resource_grants_repo

    pkg_a = _create_package("share-partial-grant-pkg-a")
    pkg_b = _create_package("share-partial-grant-pkg-b")
    data_apps_repo().create(slug="share-partial-grant", name="Share Partial Grant", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("share-partial-grant", [pkg_a, pkg_b])
    data_apps_repo().set_data_identity("share-partial-grant", "viewer")
    gid = _group_with_member("owner1", "share-partial-grant-grp")
    resource_grants_repo().create(group_id=gid, resource_type="data_package", resource_id=pkg_a)

    r = client.put("/api/sharing/data_app/share-partial-grant", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "recipient_missing_package_grant"
    assert detail["missing_package_grants"] == {pkg_b: [gid]}


def test_owner_mode_warning_fires_independently_even_when_recipient_has_grants(tmp_path, monkeypatch, pg_engine):
    """Regression: the recipient holding grants on every declared package
    must not suppress the EXISTING owner-mode-plus-packages warning — the
    two checks are independent and either can fire on its own."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo, resource_grants_repo

    pkg_id = _create_package("share-owner-has-grant-pkg")
    data_apps_repo().create(slug="share-owner-has-grant", name="Share Owner Has Grant", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("share-owner-has-grant", [pkg_id])
    # Still 'owner' identity (default) — the masking risk.
    gid = _group_with_member("owner1", "share-owner-has-grant-grp")
    resource_grants_repo().create(group_id=gid, resource_type="data_package", resource_id=pkg_id)

    r = client.put("/api/sharing/data_app/share-owner-has-grant", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "broad_share_needs_confirmation"

    r = client.put(
        "/api/sharing/data_app/share-owner-has-grant",
        json={"group_ids": [gid], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text


def test_patch_declaring_package_on_already_shared_app_checks_recipient_grant(tmp_path, monkeypatch, pg_engine):
    """The PATCH-time re-check (issue #2554 phase 4) — declaring a new
    package on an already-broadly-shared app must also check the existing
    audience holds a grant on it."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    pkg_id = _create_package("share-then-pkg-grant-pkg")
    data_apps_repo().create(
        slug="share-then-pkg-grant", name="Share Then Pkg Grant", owner_user_id="owner1", repo_mode="linked"
    )
    data_apps_repo().set_data_identity("share-then-pkg-grant", "viewer")
    gid = _group_with_member("owner1", "share-then-pkg-grant-grp")

    # Share broadly FIRST, while no packages are declared — correctly allowed.
    r = client.put("/api/sharing/data_app/share-then-pkg-grant", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text

    # Now declare a package the audience has no grant on.
    r = client.patch(
        "/api/data-apps/share-then-pkg-grant", json={"data_package_ids": [pkg_id]}, headers=_auth(owner_token)
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "recipient_missing_package_grant"
    assert detail["missing_package_grants"] == {pkg_id: [gid]}
    assert (
        client.get("/api/data-apps/share-then-pkg-grant", headers=_auth(owner_token)).json()["data_package_ids"] == []
    )

    # Confirmed: it goes through.
    r = client.patch(
        "/api/data-apps/share-then-pkg-grant",
        json={"data_package_ids": [pkg_id], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data_package_ids"] == [pkg_id]


# ---------------------------------------------------------------------------
# Reordering the same risky state around the guard (security review finding,
# 2026-09-16): the sharing endpoint only sees the state AT SHARE TIME. Setting
# data_package_ids, or flipping data_identity back to 'owner', on an app
# that's ALREADY broadly shared must hit the SAME guard via the PATCH
# endpoint — otherwise sharing-then-declaring reaches the risky state with no
# confirmation ever asked.
# ---------------------------------------------------------------------------


def test_declaring_packages_after_already_broadly_shared_needs_confirmation(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    pkg_aaa = _create_package("declaring-packages-a-a")
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="share-then-pkg", name="Share Then Pkg", owner_user_id="owner1", repo_mode="linked")
    gid = _group_with_member("owner1", "share-then-pkg-grp")

    # Share broadly FIRST, while no packages are declared — correctly allowed.
    r = client.put("/api/sharing/data_app/share-then-pkg", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text

    # Now declare packages on the ALREADY broadly-shared app — must be
    # refused the same way sharing-after-declaring would be.
    r = client.patch("/api/data-apps/share-then-pkg", json={"data_package_ids": [pkg_aaa]}, headers=_auth(owner_token))
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "broad_share_needs_confirmation"

    # Declaration must not have applied.
    assert client.get("/api/data-apps/share-then-pkg", headers=_auth(owner_token)).json()["data_package_ids"] == []

    # Confirmed: it goes through.
    r = client.patch(
        "/api/data-apps/share-then-pkg",
        json={"data_package_ids": [pkg_aaa], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data_package_ids"] == [pkg_aaa]


def test_flipping_to_owner_after_already_broadly_shared_needs_confirmation(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo, resource_grants_repo

    pkg_id = _create_package("share-then-owner-pkg")
    data_apps_repo().create(slug="share-then-owner", name="Share Then Owner", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("share-then-owner", [pkg_id])
    data_apps_repo().set_data_identity("share-then-owner", "viewer")
    gid = _group_with_member("owner1", "share-then-owner-grp")
    # The recipient holds a grant on the declared package — isolates this
    # test to the owner-mode masking check, independent of the phase-4
    # missing-grant check exercised elsewhere in this file.
    resource_grants_repo().create(group_id=gid, resource_type="data_package", resource_id=pkg_id)

    # Share broadly while in viewer mode — correctly allowed, no risk yet.
    r = client.put("/api/sharing/data_app/share-then-owner", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text

    # Now flip back to owner mode on the ALREADY broadly-shared app with
    # packages declared — must be refused.
    r = client.patch("/api/data-apps/share-then-owner", json={"data_identity": "owner"}, headers=_auth(owner_token))
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "broad_share_needs_confirmation"

    # Identity must not have flipped.
    assert client.get("/api/data-apps/share-then-owner", headers=_auth(owner_token)).json()["data_identity"] == "viewer"

    # Confirmed: it goes through.
    r = client.patch(
        "/api/data-apps/share-then-owner",
        json={"data_identity": "owner", "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data_identity"] == "owner"


def _stub_draft_git(monkeypatch):
    import src.data_apps.git_repos as git_repos
    from app.api import data_apps as api

    monkeypatch.setattr(git_repos, "ensure_branch", lambda *a, **k: None)
    monkeypatch.setattr(git_repos, "delete_branch", lambda *a, **k: None)
    monkeypatch.setattr(api, "_git_url_for_caller", lambda row, request, user=None: "https://git.example/clone")
    monkeypatch.setattr(api, "_require_owner_can_author", lambda row, for_user=None: None)


def test_draft_inherits_parent_identity_and_follows_later_changes(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from app.api import data_apps as api
    from src.repositories import data_apps_repo

    _stub_draft_git(monkeypatch)
    redeployed: list[str] = []
    monkeypatch.setattr(api, "redeploy_current", lambda row: redeployed.append(row["slug"]))
    monkeypatch.setattr(api, "_await_container_ready", lambda slug, budget: "ready")

    repo = data_apps_repo()
    repo.create(slug="drafty", name="Drafty", owner_user_id="owner1")
    repo.set_data_identity("drafty", "viewer")

    r = client.post("/api/data-apps/drafty/drafts", json={"branch": "init"}, headers=_auth(owner_token))
    assert r.status_code == 201, r.text
    running_slug = r.json()["slug"]
    r = client.post("/api/data-apps/drafty/drafts", json={"branch": "idle"}, headers=_auth(owner_token))
    assert r.status_code == 201, r.text
    idle_slug = r.json()["slug"]

    got = client.get(f"/api/data-apps/{running_slug}", headers=_auth(owner_token))
    assert got.json()["data_identity"] == "viewer"

    repo.set_state(repo.get_by_slug(running_slug)["id"], "running")

    r = client.patch("/api/data-apps/drafty", json={"data_identity": "owner"}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text
    by_slug = {d["slug"]: d["redeploy"] for d in r.json()["redeploy"]["drafts"]}
    assert set(by_slug) == {running_slug, idle_slug}

    for slug in (running_slug, idle_slug):
        assert client.get(f"/api/data-apps/{slug}", headers=_auth(owner_token)).json()["data_identity"] == "owner"
    assert running_slug in redeployed
    assert idle_slug not in redeployed
    assert repo.get_by_slug(running_slug)["state"] == "running"

    r = client.patch(f"/api/data-apps/{running_slug}", json={"data_identity": "viewer"}, headers=_auth(owner_token))
    assert r.status_code == 400
    assert r.json()["detail"] == "draft_has_no_data_identity"


def test_busy_draft_keeps_its_identity_and_is_reported_busy(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from app.api import data_apps as api
    from src.repositories import data_apps_repo

    _stub_draft_git(monkeypatch)
    monkeypatch.setattr(api, "redeploy_current", lambda row: None)
    monkeypatch.setattr(api, "_await_container_ready", lambda slug, budget: "ready")

    repo = data_apps_repo()
    repo.create(slug="busy-parent", name="Busy Parent", owner_user_id="owner1")
    repo.set_data_identity("busy-parent", "viewer")
    r = client.post("/api/data-apps/busy-parent/drafts", json={"branch": "init"}, headers=_auth(owner_token))
    assert r.status_code == 201, r.text
    draft_slug = r.json()["slug"]

    acquired, holder = api.try_acquire_op_lease(draft_slug)
    assert acquired
    try:
        r = client.patch("/api/data-apps/busy-parent", json={"data_identity": "owner"}, headers=_auth(owner_token))
    finally:
        api.release_op_lease(draft_slug, holder)
    assert r.status_code == 200, r.text
    assert r.json()["redeploy"]["drafts"] == [
        {
            "slug": draft_slug,
            "redeploy": {"triggered": False, "detail": "busy"},
            "data_identity": "viewer",
        }
    ]
    assert client.get(f"/api/data-apps/{draft_slug}", headers=_auth(owner_token)).json()["data_identity"] == "viewer"


def test_duckdb_create_draft_still_succeeds(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("duckdb", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    _stub_draft_git(monkeypatch)
    data_apps_repo().create(slug="duck-drafty", name="Duck Drafty", owner_user_id="owner1")

    r = client.post("/api/data-apps/duck-drafty/drafts", json={"branch": "init"}, headers=_auth(owner_token))
    assert r.status_code == 201, r.text
    got = client.get(f"/api/data-apps/{r.json()['slug']}", headers=_auth(owner_token))
    assert got.json()["data_identity"] == "owner"


# ---------------------------------------------------------------------------
# DuckDB — fails clean on write, reads default to []
# ---------------------------------------------------------------------------


def test_duckdb_patch_answers_a_typed_501(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("duckdb", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="linked-duck", name="Linked", owner_user_id="owner1", repo_mode="linked")

    r = client.patch("/api/data-apps/linked-duck", json={"data_package_ids": ["pkg_aaa"]}, headers=_auth(owner_token))
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


def test_duckdb_serializer_defaults_to_empty_list(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("duckdb", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="duck-app", name="Duck App", owner_user_id="owner1")

    r = client.get("/api/data-apps/duck-app", headers=_auth(owner_token))
    assert r.status_code == 200, r.text
    assert r.json()["data_package_ids"] == []


# ---------------------------------------------------------------------------
# Devin Review on #2599, fix 1 — a mixed PATCH body must validate every
# field BEFORE writing any of them: an earlier field's write must not
# persist when a later field's check fails.
# ---------------------------------------------------------------------------


def test_patch_mixed_body_does_not_partially_apply_on_hosted_app(tmp_path, monkeypatch, pg_engine):
    """{"description": ..., "data_package_ids": [...]} on a HOSTED
    (internal, non-linked) app must fail entirely on the package check —
    the description must NOT have been written first."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="mixed-hosted", name="Mixed Hosted", owner_user_id="owner1")
    data_apps_repo().set_description_override("mixed-hosted", "old description")

    r = client.patch(
        "/api/data-apps/mixed-hosted",
        json={"description": "new description", "data_package_ids": ["pkg_a"]},
        headers=_auth(owner_token),
    )
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == "hosted_app_data_package_ids_via_deploy"

    # The description write must not have applied either.
    body = client.get("/api/data-apps/mixed-hosted", headers=_auth(owner_token)).json()
    assert body["effective_description"] == "old description"


def test_patch_mixed_body_does_not_partially_apply_on_duckdb(tmp_path, monkeypatch, pg_engine):
    """A linked app on DuckDB: the identity/description write must not land
    before the RequiresPostgresBackend 501 on the package write."""
    client, _admin = _client("duckdb", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="mixed-duck", name="Mixed Duck", owner_user_id="owner1", repo_mode="linked")
    data_apps_repo().set_description_override("mixed-duck", "old description")

    r = client.patch(
        "/api/data-apps/mixed-duck",
        json={"description": "new description", "data_package_ids": ["pkg_a"]},
        headers=_auth(owner_token),
    )
    assert r.status_code == 501, r.text

    body = client.get("/api/data-apps/mixed-duck", headers=_auth(owner_token)).json()
    assert body["effective_description"] == "old description"


# ---------------------------------------------------------------------------
# Devin Review on #2599, fix 2 — only a mutation that CREATES or WIDENS the
# risk should need confirmation, never one that narrows it.
# ---------------------------------------------------------------------------


def test_patch_owner_to_viewer_flip_needs_no_confirmation_even_without_grants(tmp_path, monkeypatch, pg_engine):
    """Switching data_identity from 'owner' to 'viewer' never increases
    exposure — it must succeed unconfirmed even though the sharing audience
    lacks a grant on the declared package (missing_package_grants doesn't
    care about identity, so re-running it here would be a false positive)."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from app.services.library_sharing import set_shares
    from src.repositories import data_apps_repo

    pkg_id = _create_package("owner-to-viewer-pkg")
    data_apps_repo().create(slug="owner-to-viewer", name="Owner To Viewer", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("owner-to-viewer", [pkg_id])
    gid = _group_with_member("owner1", "owner-to-viewer-grp")
    # Bypass the API guard to set up the pre-existing (already risky,
    # already shared) state directly — that state existed before this test's
    # mutation and is not what's under test here.
    set_shares(
        resource_type="data_app", resource_id="owner-to-viewer", group_ids=[gid], actor_id="owner1", is_admin=True
    )

    r = client.patch("/api/data-apps/owner-to-viewer", json={"data_identity": "viewer"}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text
    assert r.json()["data_identity"] == "viewer"


def test_share_narrowing_needs_no_confirmation_even_without_grants(tmp_path, monkeypatch, pg_engine):
    """A PUT that only REMOVES a group (no new group added) must not need
    confirmation for the missing-grant check, even if the remaining group(s)
    still lack a grant."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from app.services.library_sharing import set_shares
    from src.repositories import data_apps_repo, resource_grants_repo

    pkg_id = _create_package("narrow-share-pkg")
    data_apps_repo().create(slug="narrow-share", name="Narrow Share", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("narrow-share", [pkg_id])
    data_apps_repo().set_data_identity("narrow-share", "viewer")
    gid_a = _group_with_member("owner1", "narrow-share-grp-a")
    gid_b = _group_with_member("owner1", "narrow-share-grp-b")
    resource_grants_repo().create(group_id=gid_a, resource_type="data_package", resource_id=pkg_id)
    # gid_b has NO grant — set up directly, bypassing the API guard, since
    # this pre-existing state is not what this test is about.
    set_shares(
        resource_type="data_app", resource_id="narrow-share", group_ids=[gid_a, gid_b], actor_id="owner1", is_admin=True
    )

    # Narrow to just gid_a (which already had a grant) — removes gid_b,
    # adds nobody.
    r = client.put("/api/sharing/data_app/narrow-share", json={"group_ids": [gid_a]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text


def test_share_adding_new_ungranted_group_still_needs_confirmation(tmp_path, monkeypatch, pg_engine):
    """Regression: adding a NEW group without a grant must still require
    confirmation — only narrowing is exempt."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from app.services.library_sharing import set_shares
    from src.repositories import data_apps_repo, resource_grants_repo

    pkg_id = _create_package("add-group-pkg")
    data_apps_repo().create(slug="add-group", name="Add Group", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("add-group", [pkg_id])
    data_apps_repo().set_data_identity("add-group", "viewer")
    gid_a = _group_with_member("owner1", "add-group-grp-a")
    gid_b = _group_with_member("owner1", "add-group-grp-b")
    resource_grants_repo().create(group_id=gid_a, resource_type="data_package", resource_id=pkg_id)
    set_shares(resource_type="data_app", resource_id="add-group", group_ids=[gid_a], actor_id="owner1", is_admin=True)

    # Add gid_b, which has no grant.
    r = client.put("/api/sharing/data_app/add-group", json={"group_ids": [gid_a, gid_b]}, headers=_auth(owner_token))
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "recipient_missing_package_grant"
    assert detail["missing_package_grants"] == {pkg_id: [gid_b]}


# ---------------------------------------------------------------------------
# Devin Review on #2599, fix 3 — `repo_mode == "external"` hosted apps have
# no repo Agnes ever reads (same as `linked`), so they need the same direct
# PATCH write path; only `internal` keeps the deploy-hook-only refusal.
# ---------------------------------------------------------------------------


def test_patch_sets_data_package_ids_on_an_external_hosted_app(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    pkg_aaa = _create_package("patch-sets-data-pack-a")
    from src.repositories import data_apps_repo

    data_apps_repo().create(
        slug="external-pkg",
        name="External",
        owner_user_id="owner1",
        repo_mode="external",
        repo_url="https://example.com/repo.git",
    )

    r = client.patch("/api/data-apps/external-pkg", json={"data_package_ids": [pkg_aaa]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text
    assert r.json()["data_package_ids"] == [pkg_aaa]


def test_patch_rejects_empty_duplicate_and_unknown_package_ids(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    real = _create_package("real-package")
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="bad-pkgs", name="Bad", owner_user_id="owner1", repo_mode="linked")
    r = client.patch(
        "/api/data-apps/bad-pkgs",
        json={"data_package_ids": [real, real, "pkg_ghost", ""]},
        headers=_auth(owner_token),
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == {
        "error": "invalid_data_package_ids",
        "unknown": ["pkg_ghost", ""],
        "duplicates": [real],
    }
    assert client.get("/api/data-apps/bad-pkgs", headers=_auth(owner_token)).json()["data_package_ids"] == []


# ---------------------------------------------------------------------------
# Devin Review on #2599, fix 6 — reasonable size bounds on data_package_ids.
# ---------------------------------------------------------------------------


def test_patch_rejects_oversized_data_package_ids_list(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="oversized-list", name="Oversized List", owner_user_id="owner1", repo_mode="linked")

    r = client.patch(
        "/api/data-apps/oversized-list",
        json={"data_package_ids": [f"pkg_{i}" for i in range(51)]},
        headers=_auth(owner_token),
    )
    assert r.status_code == 422, r.text


def test_patch_rejects_oversized_data_package_id(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="oversized-id", name="Oversized Id", owner_user_id="owner1", repo_mode="linked")

    r = client.patch(
        "/api/data-apps/oversized-id",
        json={"data_package_ids": ["x" * 201]},
        headers=_auth(owner_token),
    )
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# Devin Review on #2599, round 5 — non-widening updates must never need
# confirmation, and a forbidden group must 403 before either guard runs.
# ---------------------------------------------------------------------------


def test_share_no_op_resend_needs_no_confirmation(tmp_path, monkeypatch, pg_engine):
    """Resending the EXACT current audience is not a widening mutation —
    even though the resulting state is still "owner mode + packages +
    broadly shared", nothing NEW is being exposed by this call."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo, resource_grants_repo

    pkg_id = _create_package("share-noop-pkg")
    data_apps_repo().create(slug="share-noop", name="Share Noop", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("share-noop", [pkg_id])
    gid = _group_with_member("owner1", "share-noop-grp")
    resource_grants_repo().create(group_id=gid, resource_type="data_package", resource_id=pkg_id)

    r = client.put(
        "/api/sharing/data_app/share-noop",
        json={"group_ids": [gid], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text

    # Resend the SAME group_ids, unconfirmed — must succeed without a 409.
    r = client.put("/api/sharing/data_app/share-noop", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text


def test_share_narrowing_owner_mode_needs_no_confirmation(tmp_path, monkeypatch, pg_engine):
    """Narrowing from [A, B] to [A] removes exposure — it must never need
    confirmation even though the resulting state is still risky for A."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo, resource_grants_repo

    pkg_id = _create_package("share-narrow-owner-pkg")
    data_apps_repo().create(slug="share-narrow-owner", name="Share Narrow Owner", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("share-narrow-owner", [pkg_id])
    gid_a = _group_with_member("owner1", "share-narrow-owner-a")
    gid_b = _group_with_member("owner1", "share-narrow-owner-b")
    resource_grants_repo().create(group_id=gid_a, resource_type="data_package", resource_id=pkg_id)
    resource_grants_repo().create(group_id=gid_b, resource_type="data_package", resource_id=pkg_id)

    r = client.put(
        "/api/sharing/data_app/share-narrow-owner",
        json={"group_ids": [gid_a, gid_b], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text

    # Narrow to [A] only, unconfirmed — must succeed.
    r = client.put("/api/sharing/data_app/share-narrow-owner", json={"group_ids": [gid_a]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text


def test_resending_the_current_identity_needs_no_authoring_capability(tmp_path, monkeypatch, pg_engine):
    """A client that PATCHes its whole body resends the identity it already
    has. That changes nothing and redeploys nothing, so it must not need the
    authoring capability — only an actual change does, because only a change
    re-clones the app's branch."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo, resource_grants_repo

    data_apps_repo().create(slug="noop-identity-authz", name="Noop Identity", owner_user_id="owner1")
    assert resource_grants_repo().delete_by_resource("data_app_authoring", "data_app_authoring") >= 1

    r = client.patch(
        "/api/data-apps/noop-identity-authz",
        json={"data_identity": "owner", "description": "edited"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert r.status_code == 200, r.text


def test_changing_the_identity_does_need_the_authoring_capability(tmp_path, monkeypatch, pg_engine):
    """The other half: a real change redeploys, so it is authoring."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo, resource_grants_repo

    data_apps_repo().create(slug="real-identity-authz", name="Real Identity", owner_user_id="owner1")
    assert resource_grants_repo().delete_by_resource("data_app_authoring", "data_app_authoring") >= 1

    r = client.patch(
        "/api/data-apps/real-identity-authz",
        json={"data_identity": "viewer"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert r.status_code == 403, r.text


def test_patch_resending_the_same_identity_needs_no_confirmation(tmp_path, monkeypatch, pg_engine):
    """PATCHing the already-stored 'owner' identity is a no-op — it must
    never need confirmation even on an already-broadly-shared, ungranted
    app (the risky state pre-exists this call, unwidened by it)."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo, resource_grants_repo

    pkg_id = _create_package("patch-noop-identity-pkg")
    data_apps_repo().create(slug="patch-noop-identity", name="Patch Noop Identity", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("patch-noop-identity", [pkg_id])
    gid = _group_with_member("owner1", "patch-noop-identity-grp")
    resource_grants_repo().create(group_id=gid, resource_type="data_package", resource_id=pkg_id)
    r = client.put(
        "/api/sharing/data_app/patch-noop-identity",
        json={"group_ids": [gid], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text

    # Resend the SAME identity ("owner", already stored), unconfirmed.
    r = client.patch("/api/data-apps/patch-noop-identity", json={"data_identity": "owner"}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text


def test_patch_resending_the_same_packages_needs_no_confirmation(tmp_path, monkeypatch, pg_engine):
    """PATCHing the exact already-declared package list is a no-op — an
    already-confirmed missing grant on that package must not re-block it."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    pkg_id = _create_package("patch-noop-packages-pkg")
    data_apps_repo().create(
        slug="patch-noop-packages", name="Patch Noop Packages", owner_user_id="owner1", repo_mode="linked"
    )
    gid = _group_with_member("owner1", "patch-noop-packages-grp")
    r = client.put("/api/sharing/data_app/patch-noop-packages", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text
    r = client.patch(
        "/api/data-apps/patch-noop-packages",
        json={"data_package_ids": [pkg_id], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text

    # Resend the SAME package list, unconfirmed — no new package, no new
    # groups: must succeed even though gid still has no grant on pkg_id.
    r = client.patch(
        "/api/data-apps/patch-noop-packages", json={"data_package_ids": [pkg_id]}, headers=_auth(owner_token)
    )
    assert r.status_code == 200, r.text


def test_share_forbidden_group_returns_403_not_409(tmp_path, monkeypatch, pg_engine):
    """A group the caller may not share into must 403, even when it would
    also happen to trip the missing-package-grant guard — authorization
    comes first (Devin Review on #2599, round 5)."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    pkg_id = _create_package("share-forbidden-pkg")
    data_apps_repo().create(slug="share-forbidden", name="Share Forbidden", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("share-forbidden", [pkg_id])
    data_apps_repo().set_data_identity("share-forbidden", "viewer")

    r = client.put(
        "/api/sharing/data_app/share-forbidden",
        json={"group_ids": ["not-a-real-group-id"]},
        headers=_auth(owner_token),
    )
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "group_not_shareable"


# ---------------------------------------------------------------------------
# Devin Review on #2599 (security) — concurrent PATCH requests must not each
# validate against the OTHER's pre-mutation state.
# ---------------------------------------------------------------------------


def test_share_replacing_everyone_with_a_named_group_is_narrowing(tmp_path, monkeypatch, pg_engine):
    """Replacing the `everyone` sentinel with one named group is a NARROWING
    move — every member of that group already had access through `everyone`,
    and everyone else is losing it — even though the named group's id was
    absent from the old (sentinel-only) audience. A raw identifier
    difference flags the named group as "newly added" and wrongly demands
    confirmation for both the owner-mode-masking check (still `owner`
    identity, packages declared) and the missing-grant check (the named
    group has no grant), even though neither risk is actually NEW here
    (Devin Review on #2599)."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from app.services.library_sharing import set_shares
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.repositories import data_apps_repo

    pkg_id = _create_package("everyone-narrow-pkg")
    data_apps_repo().create(slug="everyone-narrow", name="Everyone Narrow", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("everyone-narrow", [pkg_id])
    # Stays in the default 'owner' identity — the exact state that would
    # otherwise trip the owner-mode masking check on a "newly added" group.
    gid = _group_with_member("owner1", "everyone-narrow-grp")
    # No grant on gid — this pre-existing state is not what this test is
    # about; only the missing-grant check on gid must not incorrectly fire.
    set_shares(
        resource_type="data_app",
        resource_id="everyone-narrow",
        group_ids=[EVERYONE_TARGET_ID],
        actor_id="owner1",
        is_admin=True,
    )

    r = client.put("/api/sharing/data_app/everyone-narrow", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text


def test_patch_package_ids_serializes_on_the_same_op_lease_as_identity(tmp_path, monkeypatch, pg_engine):
    """`data_identity` and `data_package_ids` now share ONE per-slug op
    lease (previously only a real `data_identity` change took it). Without
    this, two concurrent PATCH requests on the same app — one flipping
    identity to `owner`, the other declaring a package — could each read the
    OTHER's pre-mutation value, each independently pass the broad-share
    guard, and their combined writes land in exactly the "broadly shared +
    owner mode + packages declared" state `confirm_broad_share` exists to
    gate, without either request ever seeing it. Proven here by holding the
    lease externally (the same lease `deploy_data_app`/`stop_data_app` take)
    and confirming a `data_package_ids`-only PATCH now blocks on it too."""
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    pkg_aaa = _create_package("patch-package-ids-se-a")
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="lease-race", name="Lease Race", owner_user_id="owner1", repo_mode="linked")

    from app.api.data_apps import release_op_lease, try_acquire_op_lease

    acquired, holder = try_acquire_op_lease("lease-race")
    assert acquired
    try:
        r = client.patch(
            "/api/data-apps/lease-race",
            json={"data_package_ids": [pkg_aaa]},
            headers=_auth(owner_token),
        )
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "operation_in_progress"
    finally:
        release_op_lease("lease-race", holder)

    # Lease released — the same request now proceeds normally.
    r = client.patch(
        "/api/data-apps/lease-race",
        json={"data_package_ids": [pkg_aaa]},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data_package_ids"] == [pkg_aaa]


def _package_with_table(slug: str, table_id: str, policy_sql: str | None) -> str:
    from src.repositories import data_packages_repo, table_registry_repo

    table_registry_repo().register(id=table_id, name=table_id, source_type="local", query_mode="local")
    if policy_sql is not None:
        table_registry_repo().set_access_policy(table_id, policy_sql, None, "test")
    pkg_id = _create_package(slug)
    data_packages_repo().add_table(pkg_id, table_id, added_by="test")
    return pkg_id


def test_broad_share_confirmation_names_packages_with_row_policy(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    detail_pkg = _package_with_table("rls-detail-pkg", "rls_detail_tbl", "SELECT * FROM rls_detail_tbl")
    kpi_pkg = _package_with_table("rls-kpi-pkg", "rls_kpi_tbl", None)
    data_apps_repo().create(slug="rls-share", name="Rls Share", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("rls-share", [detail_pkg, kpi_pkg])
    gid = _group_with_member("owner1", "rls-share-grp")

    r = client.put("/api/sharing/data_app/rls-share", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "broad_share_needs_confirmation"
    assert detail["rls_package_ids"] == [detail_pkg]
    assert detail_pkg in detail["hint"]
    assert "Access policies (row filters or column masks)" in detail["hint"]


def test_broad_share_confirmation_without_row_policy_keeps_the_generic_hint(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    kpi_pkg = _package_with_table("plain-kpi-pkg", "plain_kpi_tbl", None)
    data_apps_repo().create(slug="plain-share", name="Plain Share", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("plain-share", [kpi_pkg])
    gid = _group_with_member("owner1", "plain-share-grp")

    r = client.put("/api/sharing/data_app/plain-share", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["rls_package_ids"] == []
    assert "Access policies (row filters or column masks)" not in detail["hint"]


def test_patch_confirmation_names_packages_with_row_policy(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    detail_pkg = _package_with_table("rls-patch-pkg", "rls_patch_tbl", "SELECT * FROM rls_patch_tbl")
    data_apps_repo().create(slug="rls-patch", name="Rls Patch", owner_user_id="owner1", repo_mode="linked")
    gid = _group_with_member("owner1", "rls-patch-grp")
    r = client.put("/api/sharing/data_app/rls-patch", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text

    r = client.patch(
        "/api/data-apps/rls-patch",
        json={"data_package_ids": [detail_pkg]},
        headers=_auth(owner_token),
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "broad_share_needs_confirmation"
    assert detail["rls_package_ids"] == [detail_pkg]


def test_linked_app_share_hint_does_not_recommend_viewer_identity(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    detail_pkg = _package_with_table("rls-linked-pkg", "rls_linked_tbl", "SELECT * FROM rls_linked_tbl")
    data_apps_repo().create(slug="rls-linked", name="Rls Linked", owner_user_id="owner1", repo_mode="linked")
    data_apps_repo().set_data_package_ids("rls-linked", [detail_pkg])
    gid = _group_with_member("owner1", "rls-linked-grp")

    r = client.put("/api/sharing/data_app/rls-linked", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["rls_package_ids"] == [detail_pkg]
    assert "data_identity='viewer'" not in detail["hint"]
    assert "Agnes does not run this app" in detail["hint"]


def _confirmation_audits(resource: str) -> list[dict]:
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="data_app.broad_share_confirmed", resource=resource, limit=50)
    return rows


def test_confirmed_broad_share_is_audited_with_the_policy_packages(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    detail_pkg = _package_with_table("rls-audit-pkg", "rls_audit_tbl", "SELECT * FROM rls_audit_tbl")
    data_apps_repo().create(slug="rls-audit", name="Rls Audit", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("rls-audit", [detail_pkg])
    gid = _group_with_member("owner1", "rls-audit-grp")

    r = client.put(
        "/api/sharing/data_app/rls-audit",
        json={"group_ids": [gid], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text

    confirmed = _confirmation_audits("data_app:rls-audit")
    assert len(confirmed) == 1
    params = confirmed[0]["params"]
    if isinstance(params, str):
        import json

        params = json.loads(params)
    assert params["rls_package_ids"] == [detail_pkg]
    assert params["group_ids"] == [gid]


def test_confirmed_share_without_any_risk_writes_no_confirmation_audit(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="calm-audit", name="Calm Audit", owner_user_id="owner1")
    gid = _group_with_member("owner1", "calm-audit-grp")

    r = client.put(
        "/api/sharing/data_app/calm-audit",
        json={"group_ids": [gid], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text
    assert _confirmation_audits("data_app:calm-audit") == []


def test_a_confirmed_everyone_share_with_no_carrier_group_writes_no_false_audit(tmp_path, monkeypatch, pg_engine):
    client, _admin = _client("pg", tmp_path, monkeypatch, pg_engine)
    owner_token, _ = _owner()
    from app.services import library_sharing
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.repositories import data_apps_repo

    detail_pkg = _package_with_table("rls-no-carrier-pkg", "rls_no_carrier_tbl", "SELECT * FROM rls_no_carrier_tbl")
    data_apps_repo().create(slug="rls-no-carrier", name="Rls No Carrier", owner_user_id="owner1")
    data_apps_repo().set_data_package_ids("rls-no-carrier", [detail_pkg])
    monkeypatch.setattr(library_sharing, "carrier_group_id", lambda: None)

    r = client.put(
        "/api/sharing/data_app/rls-no-carrier",
        json={"group_ids": [EVERYONE_TARGET_ID], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["group_ids"] == []
    assert _confirmation_audits("data_app:rls-no-carrier") == []
