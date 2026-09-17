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
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="linked-pkg", name="Linked", owner_user_id="owner1", repo_mode="linked")

    r = client.patch(
        "/api/data-apps/linked-pkg", json={"data_package_ids": ["pkg_aaa", "pkg_bbb"]}, headers=_auth(owner_token)
    )
    assert r.status_code == 200, r.text
    assert r.json()["data_package_ids"] == ["pkg_aaa", "pkg_bbb"]

    r = client.get("/api/data-apps/linked-pkg", headers=_auth(owner_token))
    assert r.json()["data_package_ids"] == ["pkg_aaa", "pkg_bbb"]

    # A stranger is refused, and nothing changes.
    r = client.patch("/api/data-apps/linked-pkg", json={"data_package_ids": []}, headers=_auth(stranger_token))
    assert r.status_code == 403
    assert client.get("/api/data-apps/linked-pkg", headers=_auth(owner_token)).json()["data_package_ids"] == [
        "pkg_aaa",
        "pkg_bbb",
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
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="share-then-pkg", name="Share Then Pkg", owner_user_id="owner1", repo_mode="linked")
    gid = _group_with_member("owner1", "share-then-pkg-grp")

    # Share broadly FIRST, while no packages are declared — correctly allowed.
    r = client.put("/api/sharing/data_app/share-then-pkg", json={"group_ids": [gid]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text

    # Now declare packages on the ALREADY broadly-shared app — must be
    # refused the same way sharing-after-declaring would be.
    r = client.patch(
        "/api/data-apps/share-then-pkg", json={"data_package_ids": ["pkg_aaa"]}, headers=_auth(owner_token)
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "broad_share_needs_confirmation"

    # Declaration must not have applied.
    assert client.get("/api/data-apps/share-then-pkg", headers=_auth(owner_token)).json()["data_package_ids"] == []

    # Confirmed: it goes through.
    r = client.patch(
        "/api/data-apps/share-then-pkg",
        json={"data_package_ids": ["pkg_aaa"], "confirm_broad_share": True},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["data_package_ids"] == ["pkg_aaa"]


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
    from src.repositories import data_apps_repo

    data_apps_repo().create(
        slug="external-pkg",
        name="External",
        owner_user_id="owner1",
        repo_mode="external",
        repo_url="https://example.com/repo.git",
    )

    r = client.patch("/api/data-apps/external-pkg", json={"data_package_ids": ["pkg_aaa"]}, headers=_auth(owner_token))
    assert r.status_code == 200, r.text
    assert r.json()["data_package_ids"] == ["pkg_aaa"]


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
