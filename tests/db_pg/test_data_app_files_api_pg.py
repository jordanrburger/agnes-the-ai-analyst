from __future__ import annotations

import pytest
import yaml

from app.auth.jwt import create_access_token
from src.data_apps import files_store
from tests.data_app_files_fakes import InMemoryFilesStore

_REAL_FILES_OBJECT_STORE = files_store.files_object_store

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x02" * 32
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _put(client, slug, path, data, token, content_type="image/png"):
    return client.put(
        f"/api/data-apps/{slug}/files/{path}",
        content=data,
        headers={**_auth(token), "Content-Type": content_type},
    )


def _write_data_apps_config(data_dir, files_enabled=True, **overrides) -> None:
    from app import instance_config

    cfg = {"enabled": True, "allow_same_origin": True, **overrides}
    state_dir = data_dir / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "instance.yaml").write_text(
        yaml.dump({"data_apps": cfg, "features": {"data_app_files_enabled": files_enabled}})
    )
    instance_config._instance_config = None


@pytest.fixture
def store(monkeypatch):
    fake = InMemoryFilesStore()
    monkeypatch.setattr(files_store, "files_object_store", lambda: fake)
    return fake


@pytest.fixture
def env(state_backend, seeded_app_both, store):
    if state_backend != "pg":
        pytest.skip("data_app_files is PG-only - see test_data_app_files_endpoint_duckdb.py")

    _write_data_apps_config(seeded_app_both["data_dir"])

    from src.repositories import data_apps_repo, users_repo

    users_repo().create(id="owner1", email="owner@test.local", name="Owner")
    users_repo().create(id="other1", email="other@test.local", name="Other")
    app_id = data_apps_repo().create(slug="cms", name="CMS", owner_user_id="owner1")

    return {
        **seeded_app_both,
        "owner_token": create_access_token("owner1", "owner@test.local"),
        "other_token": create_access_token("other1", "other@test.local"),
        "app_id": app_id,
        "slug": "cms",
        "store": store,
    }


def _service_token(slug: str) -> str:
    from app.api.data_apps import _mint_service_token

    _token_id, jwt_token = _mint_service_token(slug, {"id": "owner1", "email": "owner@test.local"})
    return jwt_token


def _key(env, path):
    return f"data-apps/{env['app_id']}/files/{path}"


class TestPutListDelete:
    def test_owner_uploads_lists_and_deletes(self, env):
        client, slug = env["client"], env["slug"]
        resp = _put(client, slug, "img/logo.png", PNG, env["owner_token"])
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["created"] is True
        assert body["path"] == "img/logo.png"
        assert body["content_type"] == "image/png"
        assert body["size_bytes"] == len(PNG)
        assert body["serve_path"] == "_files/img/logo.png"
        assert body["url"].endswith("_files/img/logo.png")
        assert env["store"].objects[_key(env, "img/logo.png")] == PNG

        listing = client.get(f"/api/data-apps/{slug}/files", headers=_auth(env["owner_token"]))
        assert listing.status_code == 200, listing.text
        assert [f["path"] for f in listing.json()["files"]] == ["img/logo.png"]
        assert listing.json()["count"] == 1
        assert listing.json()["total_bytes"] == len(PNG)

        gone = client.delete(f"/api/data-apps/{slug}/files/img/logo.png", headers=_auth(env["owner_token"]))
        assert gone.status_code == 204, gone.text
        assert _key(env, "img/logo.png") not in env["store"].objects
        assert client.get(f"/api/data-apps/{slug}/files", headers=_auth(env["owner_token"])).json()["count"] == 0

    def test_overwrite_is_idempotent_and_replaces_the_bytes(self, env):
        client, slug = env["client"], env["slug"]
        assert _put(client, slug, "a.png", PNG, env["owner_token"]).json()["created"] is True
        again = _put(client, slug, "a.png", PNG + b"x", env["owner_token"])
        assert again.status_code == 200
        assert again.json()["created"] is False
        assert env["store"].objects[_key(env, "a.png")] == PNG + b"x"
        assert client.get(f"/api/data-apps/{slug}/files", headers=_auth(env["owner_token"])).json()["count"] == 1

    def test_listing_filters_by_prefix_and_limit(self, env):
        client, slug = env["client"], env["slug"]
        for path in ("img/a.png", "img/b.png", "docs/c.png", "imgx.png"):
            assert _put(client, slug, path, PNG, env["owner_token"]).status_code == 200
        headers = _auth(env["owner_token"])
        under_img = client.get(f"/api/data-apps/{slug}/files", params={"prefix": "img"}, headers=headers)
        assert [f["path"] for f in under_img.json()["files"]] == ["img/a.png", "img/b.png"]
        limited = client.get(f"/api/data-apps/{slug}/files", params={"limit": 2}, headers=headers)
        assert len(limited.json()["files"]) == 2
        assert limited.json()["count"] == 4

    def test_delete_of_a_missing_file_is_404(self, env):
        resp = env["client"].delete(f"/api/data-apps/{env['slug']}/files/nope.png", headers=_auth(env["owner_token"]))
        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "file_not_found"

    def test_admin_can_manage_any_apps_files(self, env):
        resp = _put(env["client"], env["slug"], "a.png", PNG, env["admin_token"])
        assert resp.status_code == 200, resp.text

    def test_the_audit_rows_carry_metadata_never_bytes(self, env):
        _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        env["client"].delete(f"/api/data-apps/{env['slug']}/files/a.png", headers=_auth(env["owner_token"]))
        from src.repositories import audit_repo

        put_rows, _ = audit_repo().query(action="data_app.file_put", resource=f"data_app:{env['slug']}")
        assert len(put_rows) == 1
        assert put_rows[0]["params"]["path"] == "a.png"
        assert put_rows[0]["params"]["size_bytes"] == len(PNG)
        assert "content" not in put_rows[0]["params"]
        del_rows, _ = audit_repo().query(action="data_app.file_delete", resource=f"data_app:{env['slug']}")
        assert len(del_rows) == 1


class TestAuthorization:
    def test_a_stranger_is_refused_everywhere(self, env):
        client, slug, other = env["client"], env["slug"], _auth(env["other_token"])
        assert client.get(f"/api/data-apps/{slug}/files", headers=other).status_code == 403
        assert _put(client, slug, "a.png", PNG, env["other_token"]).status_code == 403
        assert client.delete(f"/api/data-apps/{slug}/files/a.png", headers=other).status_code == 403

    def test_a_view_grant_alone_does_not_reach_the_surface(self, env):
        from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

        gid = user_groups_repo().create(name="viewers", description="", created_by="admin1")["id"]
        user_group_members_repo().add_member("other1", gid, source="test")
        resource_grants_repo().create(group_id=gid, resource_type="data_app", resource_id=env["slug"])
        assert _put(env["client"], env["slug"], "a.png", PNG, env["other_token"]).status_code == 403

    def test_unauthenticated_is_401(self, env):
        resp = env["client"].put(f"/api/data-apps/{env['slug']}/files/a.png", content=PNG)
        assert resp.status_code == 401

    def test_own_service_token_can_put_and_list_but_not_delete(self, env):
        client, slug = env["client"], env["slug"]
        token = _service_token(slug)
        assert _put(client, slug, "a.png", PNG, token).status_code == 200
        assert client.get(f"/api/data-apps/{slug}/files", headers=_auth(token)).status_code == 200
        resp = client.delete(f"/api/data-apps/{slug}/files/a.png", headers=_auth(token))
        assert resp.status_code == 403
        assert resp.json()["detail"] == "service_token_cannot_delete"
        assert _key(env, "a.png") in env["store"].objects

    def test_service_token_is_refused_on_a_foreign_app(self, env):
        from src.repositories import data_apps_repo

        data_apps_repo().create(slug="other-app", name="Other", owner_user_id="owner1")
        token = _service_token(env["slug"])
        assert _put(env["client"], "other-app", "a.png", PNG, token).status_code == 403
        assert env["client"].get("/api/data-apps/other-app/files", headers=_auth(token)).status_code == 403

    def test_a_viewer_token_cannot_write_or_list(self, env):
        from app.auth.data_app_viewer import mint_viewer_data_token
        from src.repositories import data_apps_repo

        data_apps_repo().set_data_identity(env["slug"], "viewer")
        row = data_apps_repo().get_by_slug(env["slug"])
        token = mint_viewer_data_token(row, {"id": "owner1", "email": "owner@test.local"})
        assert _put(env["client"], env["slug"], "a.png", PNG, token).status_code == 403
        assert env["client"].get(f"/api/data-apps/{env['slug']}/files", headers=_auth(token)).status_code == 403
        assert env["store"].objects == {}


class TestValidation:
    @pytest.mark.parametrize("path", ["%2e%2e/x.png", "a/%2e%2e/x.png", ".hidden.png", "a%5Cb.png", "a%20b.png"])
    def test_unsafe_paths_are_refused_and_nothing_is_stored(self, env, path):
        resp = _put(env["client"], env["slug"], path, PNG, env["owner_token"])
        assert resp.status_code in (404, 422), resp.text
        assert env["store"].objects == {}

    def test_dot_dot_traversal_never_stores_outside_the_app_prefix(self, env):
        resp = _put(env["client"], env["slug"], "..%2F..%2Fother/x.png", PNG, env["owner_token"])
        assert resp.status_code in (404, 422)
        assert all(k.startswith(f"data-apps/{env['app_id']}/files/") for k in env["store"].objects)

    def test_a_disallowed_content_type_is_415(self, env):
        resp = _put(env["client"], env["slug"], "a.html", b"<html>", env["owner_token"], "text/html")
        assert resp.status_code == 415
        assert resp.json()["detail"]["error"] == "content_type_not_allowed"

    def test_bytes_that_do_not_match_the_declared_image_type_are_refused(self, env):
        resp = _put(env["client"], env["slug"], "a.png", b"<html><script>1</script></html>", env["owner_token"])
        assert resp.status_code == 422
        assert resp.json()["detail"]["error"] == "content_type_mismatch"
        assert env["store"].objects == {}

    def test_an_extension_that_disagrees_with_the_type_is_refused(self, env):
        resp = _put(env["client"], env["slug"], "a.svg", PNG, env["owner_token"], "image/png")
        assert resp.status_code == 422

    def test_content_type_is_inferred_for_a_generic_upload(self, env):
        resp = _put(env["client"], env["slug"], "photo.jpeg", JPEG, env["owner_token"], "application/octet-stream")
        assert resp.status_code == 200, resp.text
        assert resp.json()["content_type"] == "image/jpeg"

    def test_empty_body_is_refused(self, env):
        assert _put(env["client"], env["slug"], "a.png", b"", env["owner_token"]).status_code == 422

    def test_oversize_by_content_length_is_413(self, env):
        _write_data_apps_config(env["data_dir"], files_max_file_bytes=64)
        resp = _put(env["client"], env["slug"], "a.png", PNG + b"x" * 100, env["owner_token"])
        assert resp.status_code == 413
        assert resp.json()["detail"]["error"] == "file_too_large"
        assert env["store"].objects == {}

    def test_oversize_without_a_declared_length_is_413(self, env):
        _write_data_apps_config(env["data_dir"], files_max_file_bytes=64)

        def _chunks():
            yield PNG
            yield b"x" * 100

        resp = env["client"].put(
            f"/api/data-apps/{env['slug']}/files/a.png",
            content=_chunks(),
            headers={**_auth(env["owner_token"]), "Content-Type": "image/png"},
        )
        assert resp.status_code == 413
        assert env["store"].objects == {}

    def test_file_count_quota(self, env):
        _write_data_apps_config(env["data_dir"], files_max_files_per_app=2)
        for name in ("a.png", "b.png"):
            assert _put(env["client"], env["slug"], name, PNG, env["owner_token"]).status_code == 200
        resp = _put(env["client"], env["slug"], "c.png", PNG, env["owner_token"])
        assert resp.status_code == 413
        assert resp.json()["detail"]["error"] == "files_quota_exceeded"
        assert resp.json()["detail"]["quota"] == "files"
        assert _key(env, "c.png") not in env["store"].objects
        assert _put(env["client"], env["slug"], "a.png", PNG + b"y", env["owner_token"]).status_code == 200

    def test_total_bytes_quota_counts_an_overwrite_net(self, env):
        _write_data_apps_config(env["data_dir"], files_max_total_bytes_per_app=len(PNG) * 2)
        assert _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"]).status_code == 200
        assert _put(env["client"], env["slug"], "b.png", PNG, env["owner_token"]).status_code == 200
        resp = _put(env["client"], env["slug"], "c.png", PNG, env["owner_token"])
        assert resp.status_code == 413
        assert resp.json()["detail"]["quota"] == "bytes"
        assert _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"]).status_code == 200


class TestStoreFailures:
    def test_every_file_route_is_coming_soon_while_the_switch_is_off(self, env):
        _write_data_apps_config(env["data_dir"], files_enabled=False)
        client, slug, token = env["client"], env["slug"], env["owner_token"]
        expected = {"error": "data_app_files_unavailable", "reason": "coming_soon"}
        for resp in (
            client.get(f"/api/data-apps/{slug}/files", headers=_auth(token)),
            _put(client, slug, "a.png", PNG, token),
            client.delete(f"/api/data-apps/{slug}/files/a.png", headers=_auth(token)),
        ):
            assert resp.status_code == 503
            assert resp.json()["detail"] == expected

    def test_listing_with_an_unconfigured_store_is_a_typed_503(self, env, monkeypatch):
        def _unavailable():
            raise files_store.FilesStoreUnavailable("object_store_not_configured")

        monkeypatch.setattr(files_store, "files_object_store", _unavailable)
        resp = env["client"].get(f"/api/data-apps/{env['slug']}/files", headers=_auth(env["owner_token"]))
        assert resp.status_code == 503
        assert resp.json()["detail"] == {"error": "data_app_files_unavailable", "reason": "object_store_not_configured"}

    def test_an_unconfigured_store_is_a_typed_503_and_writes_no_row(self, env, monkeypatch):
        def _unavailable():
            raise files_store.FilesStoreUnavailable("object_store_not_configured")

        monkeypatch.setattr(files_store, "files_object_store", _unavailable)
        resp = _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        assert resp.status_code == 503
        assert resp.json()["detail"] == {"error": "data_app_files_unavailable", "reason": "object_store_not_configured"}
        from src.repositories import data_app_files_repo

        assert data_app_files_repo().get(env["app_id"], "a.png") is None

    def test_a_failed_first_upload_leaves_no_row(self, env):
        env["store"].fail_put = True
        resp = _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        assert resp.status_code == 502
        assert resp.json()["detail"]["error"] == "object_store_error"
        from src.repositories import data_app_files_repo

        assert data_app_files_repo().get(env["app_id"], "a.png") is None

    def test_a_failed_overwrite_restores_the_previous_metadata(self, env):
        assert _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"]).status_code == 200
        from src.repositories import data_app_files_repo

        before = data_app_files_repo().get(env["app_id"], "a.png")
        env["store"].fail_put = True
        assert _put(env["client"], env["slug"], "a.png", PNG + b"zz", env["owner_token"]).status_code == 502
        after = data_app_files_repo().get(env["app_id"], "a.png")
        assert after == before
        assert env["store"].objects[_key(env, "a.png")] == PNG

    def test_a_failed_object_delete_keeps_the_row_so_it_can_be_retried(self, env):
        _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        env["store"].fail_delete = True
        resp = env["client"].delete(f"/api/data-apps/{env['slug']}/files/a.png", headers=_auth(env["owner_token"]))
        assert resp.status_code == 502
        from src.repositories import data_app_files_repo

        assert data_app_files_repo().get(env["app_id"], "a.png") is not None
        env["store"].fail_delete = False
        retry = env["client"].delete(f"/api/data-apps/{env['slug']}/files/a.png", headers=_auth(env["owner_token"]))
        assert retry.status_code == 204


class TestServing:
    def _upload(self, env, path="img/logo.png", data=PNG, content_type="image/png"):
        assert _put(env["client"], env["slug"], path, data, env["owner_token"], content_type).status_code == 200

    def test_owner_gets_the_bytes_with_hardened_headers(self, env):
        self._upload(env)
        resp = env["client"].get(f"/apps/{env['slug']}/_files/img/logo.png", headers=_auth(env["owner_token"]))
        assert resp.status_code == 200, resp.text
        assert resp.content == PNG
        assert resp.headers["content-type"] == "image/png"
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["content-security-policy"] == "sandbox"
        assert "content-disposition" not in resp.headers
        assert resp.headers["cache-control"] == "private, no-cache"
        assert resp.headers["etag"]
        assert env["store"].closed_streams == 1

    def test_if_none_match_returns_304_without_touching_the_store(self, env):
        self._upload(env)
        first = env["client"].get(f"/apps/{env['slug']}/_files/img/logo.png", headers=_auth(env["owner_token"]))
        opened = env["store"].closed_streams
        second = env["client"].get(
            f"/apps/{env['slug']}/_files/img/logo.png",
            headers={**_auth(env["owner_token"]), "If-None-Match": first.headers["etag"]},
        )
        assert second.status_code == 304
        assert env["store"].closed_streams == opened

    def test_svg_is_served_as_a_sandboxed_attachment(self, env):
        self._upload(env, "vec/a.svg", SVG, "image/svg+xml")
        resp = env["client"].get(f"/apps/{env['slug']}/_files/vec/a.svg", headers=_auth(env["owner_token"]))
        assert resp.status_code == 200
        assert resp.headers["content-disposition"] == 'attachment; filename="a.svg"'
        assert resp.headers["content-security-policy"] == "sandbox"
        assert resp.headers["x-content-type-options"] == "nosniff"

    def test_a_stranger_without_a_grant_is_403(self, env):
        self._upload(env)
        resp = env["client"].get(f"/apps/{env['slug']}/_files/img/logo.png", headers=_auth(env["other_token"]))
        assert resp.status_code == 403

    def test_a_viewer_with_a_grant_can_read(self, env):
        from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

        self._upload(env)
        gid = user_groups_repo().create(name="viewers", description="", created_by="admin1")["id"]
        user_group_members_repo().add_member("other1", gid, source="test")
        resource_grants_repo().create(group_id=gid, resource_type="data_app", resource_id=env["slug"])
        resp = env["client"].get(f"/apps/{env['slug']}/_files/img/logo.png", headers=_auth(env["other_token"]))
        assert resp.status_code == 200
        assert resp.content == PNG

    def test_unauthenticated_is_redirected_to_login(self, env):
        self._upload(env)
        resp = env["client"].get(f"/apps/{env['slug']}/_files/img/logo.png", follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"].startswith("/login")

    def test_unknown_and_traversal_paths_are_404(self, env):
        self._upload(env)
        headers = _auth(env["owner_token"])
        assert env["client"].get(f"/apps/{env['slug']}/_files/nope.png", headers=headers).status_code == 404
        assert env["client"].get(f"/apps/{env['slug']}/_files/%2e%2e/x.png", headers=headers).status_code == 404

    def test_a_file_never_leaks_across_apps(self, env):
        from src.repositories import data_apps_repo

        self._upload(env)
        data_apps_repo().create(slug="second", name="Second", owner_user_id="owner1")
        resp = env["client"].get("/apps/second/_files/img/logo.png", headers=_auth(env["owner_token"]))
        assert resp.status_code == 404

    def test_a_missing_object_behind_a_row_is_404(self, env):
        self._upload(env)
        env["store"].objects.clear()
        resp = env["client"].get(f"/apps/{env['slug']}/_files/img/logo.png", headers=_auth(env["owner_token"]))
        assert resp.status_code == 404

    def test_an_unavailable_store_is_a_typed_503(self, env, monkeypatch):
        self._upload(env)

        def _unavailable():
            raise files_store.FilesStoreUnavailable("object_store_not_configured")

        monkeypatch.setattr(files_store, "files_object_store", _unavailable)
        resp = env["client"].get(f"/apps/{env['slug']}/_files/img/logo.png", headers=_auth(env["owner_token"]))
        assert resp.status_code == 503
        assert resp.json()["detail"] == "data_app_files_unavailable"

    def test_the_namespace_is_get_only(self, env):
        resp = env["client"].post(f"/apps/{env['slug']}/_files/img/logo.png", headers=_auth(env["owner_token"]))
        assert resp.status_code == 405

    def test_files_are_served_while_the_app_is_stopped(self, env):
        from src.repositories import data_apps_repo

        self._upload(env)
        data_apps_repo().set_state(env["app_id"], "stopped", "")
        resp = env["client"].get(f"/apps/{env['slug']}/_files/img/logo.png", headers=_auth(env["owner_token"]))
        assert resp.status_code == 200


class TestLifecycle:
    def test_deleting_the_app_deletes_its_files(self, env, monkeypatch):
        import app.api.data_apps as data_apps_api

        class _Runner:
            def stop(self, slug, mode="recreate"):
                return {"container": "stopped", "ready": False}

        monkeypatch.setattr(data_apps_api, "_runner", lambda: _Runner())
        _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        _put(env["client"], env["slug"], "d/b.png", PNG, env["owner_token"])
        resp = env["client"].delete(f"/api/data-apps/{env['slug']}", headers=_auth(env["owner_token"]))
        assert resp.status_code == 204, resp.text
        assert env["store"].objects == {}
        from src.repositories import audit_repo, data_app_files_repo

        assert data_app_files_repo().list_for_app(env["app_id"]) == []
        rows, _ = audit_repo().query(action="data_app.delete", resource=f"data_app:{env['slug']}")
        assert rows[0]["params"]["files_deleted"] == 2

    def test_a_failed_purge_leaves_rows_for_the_sweep(self, env, monkeypatch):
        import app.api.data_apps as data_apps_api

        class _Runner:
            def stop(self, slug, mode="recreate"):
                return {"container": "stopped", "ready": False}

        monkeypatch.setattr(data_apps_api, "_runner", lambda: _Runner())
        _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        env["store"].fail_delete = True
        resp = env["client"].delete(f"/api/data-apps/{env['slug']}", headers=_auth(env["owner_token"]))
        assert resp.status_code == 204
        from src.repositories import data_app_files_repo

        assert len(data_app_files_repo().list_for_app(env["app_id"])) == 1

        env["store"].fail_delete = False
        sweep = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
        assert sweep.status_code == 200, sweep.text
        assert sweep.json()["orphan_files"] == {"deleted": 1, "failed": 0}
        assert data_app_files_repo().list_for_app(env["app_id"]) == []
        assert env["store"].objects == {}

    def test_the_sweep_leaves_files_of_live_apps_alone(self, env):
        _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        sweep = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
        assert sweep.json()["orphan_files"] == {"deleted": 0, "failed": 0}
        assert _key(env, "a.png") in env["store"].objects


class TestCliParity:
    @pytest.fixture
    def cli(self, env, monkeypatch):
        from tests._cli import CliRunner
        from tests.test_cli_api_parity import _patch_cli_to_testclient

        monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
        _patch_cli_to_testclient(
            monkeypatch, modules=["cli.commands.data_apps"], client=env["client"], token=env["owner_token"]
        )
        from cli.main import app as cli_app

        runner = CliRunner()
        return lambda args, input="": runner.invoke(cli_app, args, input=input)

    def _snapshot(self, env, path):
        from src.repositories import audit_repo, data_app_files_repo

        row = data_app_files_repo().get(env["app_id"], path)
        stored = {k: row[k] for k in ("path", "content_type", "size_bytes", "sha256", "uploaded_by")} if row else None
        audit, _ = audit_repo().query(resource=f"data_app:{env['slug']}", limit=50)
        actions = sorted(r["action"] for r in audit if r["action"].startswith("data_app.file_"))
        return stored, env["store"].objects.get(_key(env, path)), actions

    def _reset(self, env, path):
        from src.repositories import data_app_files_repo

        data_app_files_repo().delete(env["app_id"], path)
        env["store"].objects.pop(_key(env, path), None)

    def test_put_parity(self, env, cli, tmp_path):
        source = tmp_path / "logo.png"
        source.write_bytes(PNG)
        resp = _put(env["client"], env["slug"], "brand/logo.png", PNG, env["owner_token"])
        assert resp.status_code == 200
        via_api = self._snapshot(env, "brand/logo.png")
        self._reset(env, "brand/logo.png")

        result = cli(["app", "files", "put", env["slug"], str(source), "--as", "brand/logo.png"])
        assert result.exit_code == 0, result.output
        via_cli = self._snapshot(env, "brand/logo.png")

        assert via_api[0] == via_cli[0]
        assert via_api[1] == via_cli[1] == PNG
        assert "data_app.file_put" in via_cli[2]

    def test_rm_parity(self, env, cli):
        _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        api = env["client"].delete(f"/api/data-apps/{env['slug']}/files/a.png", headers=_auth(env["owner_token"]))
        assert api.status_code == 204
        via_api = self._snapshot(env, "a.png")

        _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        result = cli(["app", "files", "rm", env["slug"], "a.png", "--yes"])
        assert result.exit_code == 0, result.output
        via_cli = self._snapshot(env, "a.png")

        assert via_api[:2] == via_cli[:2] == (None, None)
        assert "data_app.file_delete" in via_cli[2]

    def test_ls_parity(self, env, cli):
        _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        api = env["client"].get(f"/api/data-apps/{env['slug']}/files", headers=_auth(env["owner_token"])).json()
        result = cli(["app", "files", "ls", env["slug"], "--json"])
        assert result.exit_code == 0, result.output
        import json

        assert json.loads(result.output) == api


class TestServingOrigins:
    def test_the_main_origin_refuses_files_unless_same_origin_serving_is_allowed(self, env):
        _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        _write_data_apps_config(env["data_dir"], allow_same_origin=False)
        resp = env["client"].get(f"/apps/{env['slug']}/_files/a.png", headers=_auth(env["owner_token"]))
        assert resp.status_code == 403
        assert resp.content != PNG

    def test_a_subdomain_serves_files_at_its_root(self, env):
        _put(env["client"], env["slug"], "img/a.png", PNG, env["owner_token"])
        _write_data_apps_config(env["data_dir"], allow_same_origin=False, subdomain_base="apps.example.test")
        resp = env["client"].get(
            "/_files/img/a.png",
            headers={**_auth(env["owner_token"]), "Host": f"{env['slug']}.apps.example.test"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.content == PNG
        assert resp.headers["content-security-policy"] == "sandbox"

    def test_a_subdomain_still_enforces_access(self, env):
        _put(env["client"], env["slug"], "img/a.png", PNG, env["owner_token"])
        _write_data_apps_config(env["data_dir"], allow_same_origin=False, subdomain_base="apps.example.test")
        resp = env["client"].get(
            "/_files/img/a.png",
            headers={**_auth(env["other_token"]), "Host": f"{env['slug']}.apps.example.test"},
        )
        assert resp.status_code == 403


class TestObjectStoreRelocationGuard:
    def _patch_bucket(self, env, bucket):
        return env["client"].post(
            "/api/admin/server-config",
            json={"sections": {"data_apps": {"object_store": {"bucket": bucket}}}},
            headers=_auth(env["admin_token"]),
        )

    def test_changing_bucket_is_refused_while_files_exist(self, env):
        _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        resp = self._patch_bucket(env, "a-different-bucket")
        assert resp.status_code == 409, resp.text
        assert "stranded" in resp.json()["detail"]

    def test_changing_bucket_is_allowed_once_files_are_gone(self, env):
        _put(env["client"], env["slug"], "a.png", PNG, env["owner_token"])
        deleted = env["client"].delete(f"/api/data-apps/{env['slug']}/files/a.png", headers=_auth(env["owner_token"]))
        assert deleted.status_code == 204, deleted.text
        resp = self._patch_bucket(env, "a-different-bucket")
        assert resp.status_code == 200, resp.text


class TestLocalBackend:
    def test_the_local_backend_serves_the_whole_file_lifecycle(self, env, monkeypatch):
        import app.api.data_apps as data_apps_api

        monkeypatch.setattr(files_store, "files_object_store", _REAL_FILES_OBJECT_STORE)
        files_store.reset_files_object_store_cache()
        _write_data_apps_config(env["data_dir"], files_max_files_per_app=2, object_store={"backend": "local"})
        client, slug, owner = env["client"], env["slug"], env["owner_token"]

        assert _put(client, slug, "img/a.png", PNG, owner).status_code == 200
        assert _put(client, slug, "b.png", PNG, _service_token(slug)).status_code == 200
        on_disk = env["data_dir"] / "data-apps-files" / "data-apps" / env["app_id"] / "files" / "img" / "a.png"
        assert on_disk.read_bytes() == PNG

        listing = client.get(f"/api/data-apps/{slug}/files", headers=_auth(owner))
        assert [f["path"] for f in listing.json()["files"]] == ["b.png", "img/a.png"]
        served = client.get(f"/apps/{slug}/_files/img/a.png", headers=_auth(owner))
        assert served.status_code == 200 and served.content == PNG

        over = _put(client, slug, "c.png", PNG, owner)
        assert over.status_code == 413 and over.json()["detail"]["error"] == "files_quota_exceeded"

        refused = client.delete(f"/api/data-apps/{slug}/files/b.png", headers=_auth(_service_token(slug)))
        assert refused.status_code == 403
        assert on_disk.exists()
        assert client.delete(f"/api/data-apps/{slug}/files/b.png", headers=_auth(owner)).status_code == 204

        class _Runner:
            def stop(self, slug, mode="recreate"):
                return {"container": "stopped", "ready": False}

        monkeypatch.setattr(data_apps_api, "_runner", lambda: _Runner())
        assert client.delete(f"/api/data-apps/{slug}", headers=_auth(owner)).status_code == 204
        assert not on_disk.exists()
        files_store.reset_files_object_store_cache()
