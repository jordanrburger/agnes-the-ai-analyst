from __future__ import annotations

import json

import pytest

from tests.test_data_apps_api import (  # noqa: F401
    _auth,
    admin_client,
    api_env,
    client_as_other_user,
    client_as_user,
    fake_runner,
)


@pytest.fixture
def owned(client_as_user):
    assert client_as_user.post("/api/data-apps", json={"slug": "sapp", "name": "S"}).status_code == 201
    return "sapp"


@pytest.fixture
def patch(api_env):
    def _patch(who: str, slug: str, body: dict):
        return api_env["client"].patch(f"/api/data-apps/{slug}", json=body, headers=_auth(api_env[f"{who}_pat"]))

    return _patch


def _set_state(slug, state):
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug(slug)
    data_apps_repo().set_state(row["id"], state)


class TestOwnerSleepLimits:
    @pytest.fixture
    def limited(self, api_env):
        sections = {"data_apps": {"max_idle_timeout_s": 7200}, "features": {"data_app_owner_pause": False}}
        response = api_env["client"].post(
            "/api/admin/server-config", json={"sections": sections}, headers=_auth(api_env["admin_pat"])
        )
        assert response.status_code == 200, response.text

    def test_owner_is_held_to_the_limits_and_an_admin_is_not(self, owned, patch, limited):
        r = patch("owner", "sapp", {"idle_timeout_s": 86400})
        assert (r.status_code, r.json()["detail"]) == (
            403,
            {"error": "idle_timeout_above_limit", "max_idle_timeout_s": 7200},
        )
        r = patch("owner", "sapp", {"sleep_mode": "pause"})
        assert (r.status_code, r.json()["detail"]) == (403, {"error": "admin_required_for_pause"})
        assert patch("owner", "sapp", {"idle_timeout_s": 7200}).status_code == 200
        r = patch("admin", "sapp", {"idle_timeout_s": 86400, "sleep_mode": "pause"})
        assert r.status_code == 200, r.text
        assert r.json()["sleep_limits"] == {
            "max_idle_timeout_s": 7200,
            "owner_pause_allowed": False,
            "stop_paused_after_s": 14400,
            "stop_paused_after_per_app": False,
        }

    def test_an_app_already_above_the_limits_keeps_its_setting(self, owned, patch, limited):
        assert patch("admin", "sapp", {"idle_timeout_s": 86400, "sleep_mode": "pause"}).status_code == 200
        r = patch("owner", "sapp", {"idle_timeout_s": 86400, "sleep_mode": "pause", "description": "d"})
        assert r.status_code == 200, r.text
        assert (r.json()["idle_timeout_s"], r.json()["sleep_mode"]) == (86400, "pause")

    def test_create_refuses_a_setting_above_the_limits(self, client_as_user, limited):
        r = client_as_user.post("/api/data-apps", json={"slug": "lapp", "name": "L", "sleep_mode": "pause"})
        assert (r.status_code, r.json()["detail"]) == (403, {"error": "admin_required_for_pause"})
        r = client_as_user.post("/api/data-apps", json={"slug": "lapp", "name": "L", "idle_timeout_s": 7201})
        assert r.status_code == 403


class TestLiveSettings:
    def test_idle_timeout_and_sleep_mode(self, owned, patch):
        r = patch("owner", "sapp", {"idle_timeout_s": 900, "sleep_mode": "pause"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["idle_timeout_s"] == 900
        assert body["sleep_mode"] == "pause"
        assert body["redeploy_required"] is False
        assert body["redeploy_required_fields"] == []

    @pytest.mark.parametrize(
        "body",
        [{"idle_timeout_s": 5}, {"files_cache_ttl_s": -1}, {"files_cache_ttl_s": 999999}],
    )
    def test_out_of_range_runtime_settings_clamped(self, owned, patch, body):
        assert patch("owner", "sapp", body).status_code == 400

    @pytest.mark.parametrize("field", ["files_cache_ttl_s", "stop_paused_after_s"])
    def test_postgres_only_settings_require_postgres_backend(self, owned, patch, field):
        r = patch("owner", "sapp", {field: 300})
        assert (r.status_code, r.json()["error"]) == (501, "requires_postgres_backend")

    def test_sleep_mode_validated(self, owned, patch):
        assert patch("owner", "sapp", {"sleep_mode": "explode"}).status_code == 422

    def test_stranger_forbidden(self, owned, patch):
        assert patch("other", "sapp", {"idle_timeout_s": 900}).status_code == 403

    def test_description_only_patch_has_no_redeploy_fields(self, owned, patch):
        body = patch("owner", "sapp", {"description": "d"}).json()
        assert "redeploy_required" not in body

    def test_empty_body_still_nothing_to_update(self, owned, patch):
        r = patch("owner", "sapp", {})
        assert r.status_code == 400
        assert r.json()["detail"] == "nothing_to_update"

    def test_linked_app_refused(self, client_as_user, patch):
        client_as_user.post(
            "/api/data-apps",
            json={"slug": "lnk", "name": "L", "repo_mode": "linked", "external_url": "https://example.com/x"},
        )
        r = patch("owner", "lnk", {"idle_timeout_s": 900})
        assert r.status_code == 400
        assert r.json()["detail"].startswith("linked_app_not_hosted")


class TestEnv:
    def test_concurrent_env_patch_is_serialized_by_the_op_lease(self, owned, patch):
        from app.api.data_apps import release_op_lease, try_acquire_op_lease

        acquired, holder = try_acquire_op_lease("sapp")
        assert acquired
        try:
            r = patch("owner", "sapp", {"env": {"A": "1"}})
            assert r.status_code == 409
            assert r.json()["detail"] == "operation_in_progress"
        finally:
            release_op_lease("sapp", holder)

    def test_set_and_unset(self, owned, patch):
        body = patch("owner", "sapp", {"env": {"A": "1", "B": "2"}}).json()
        assert json.loads(body["env"]) == {"A": "1", "B": "2"}
        body = patch("owner", "sapp", {"env": {"C": "3"}, "unset_env": ["A"]}).json()
        assert json.loads(body["env"]) == {"B": "2", "C": "3"}

    def test_env_change_needs_redeploy_when_running(self, owned, patch):
        _set_state("sapp", "running")
        body = patch("owner", "sapp", {"env": {"A": "1"}}).json()
        assert body["redeploy_required"] is True
        assert body["redeploy_required_fields"] == ["env"]

    def test_env_change_on_stopped_app_needs_no_redeploy(self, owned, patch):
        body = patch("owner", "sapp", {"env": {"A": "1"}}).json()
        assert body["redeploy_required"] is False
        assert body["redeploy_required_fields"] == ["env"]

    def test_unchanged_env_requires_nothing(self, owned, patch):
        patch("owner", "sapp", {"env": {"A": "1"}})
        _set_state("sapp", "running")
        body = patch("owner", "sapp", {"env": {"A": "1"}}).json()
        assert body["redeploy_required"] is False

    @pytest.mark.parametrize("name", ["AGNES_TOKEN", "AGNES_X", "AGNES_URL"])
    def test_reserved_names_refused(self, owned, patch, name):
        r = patch("owner", "sapp", {"env": {name: "x"}})
        assert r.status_code == 422
        assert r.json()["detail"] == "reserved_env_name"

    def test_invalid_name_refused(self, owned, patch):
        r = patch("owner", "sapp", {"env": {"bad-name": "x"}})
        assert r.status_code == 422
        assert r.json()["detail"] == "invalid_env_name"

    def test_value_too_large(self, owned, patch):
        r = patch("owner", "sapp", {"env": {"A": "x" * 5000}})
        assert r.status_code == 422
        assert r.json()["detail"] == "env_value_too_large"

    def test_env_visible_to_owner_and_admin_not_to_viewers(self, owned, patch, client_as_user, admin_client, api_env):
        patch("owner", "sapp", {"env": {"A": "1"}})
        assert json.loads(client_as_user.get("/api/data-apps/sapp").json()["env"]) == {"A": "1"}
        assert json.loads(admin_client.get("/api/data-apps/sapp").json()["env"]) == {"A": "1"}

        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository

        conn = get_system_db()
        try:
            gid = conn.execute("SELECT id FROM user_groups WHERE name='Everyone'").fetchone()[0]
            ResourceGrantsRepository(conn).create(group_id=gid, resource_type="data_app", resource_id="sapp")
        finally:
            conn.close()
        body = api_env["client"].get("/api/data-apps/sapp", headers=_auth(api_env["other_pat"])).json()
        assert body.get("env") is None

    def test_list_never_exposes_env(self, owned, patch, client_as_user):
        patch("owner", "sapp", {"env": {"A": "1"}})
        rows = client_as_user.get("/api/data-apps").json()
        assert all(r.get("env") is None for r in rows)

    def test_audit_has_keys_and_digest_not_values(self, owned, patch):
        from src.repositories import audit_repo

        patch("owner", "sapp", {"env": {"SOME_KEY": "super-visible-value"}})
        rows = audit_repo().query(action="data_app.settings_update", limit=5)
        assert rows
        dumped = json.dumps(rows, default=str)
        assert "super-visible-value" not in dumped
        assert "SOME_KEY" in dumped
        assert "sha256" in dumped


class TestResourceLimitsRemoved:
    @pytest.mark.parametrize("body", [{"mem_limit": "2g"}, {"cpus": 1.5}, {"mem_limit": "2g", "cpus": 1.5}])
    def test_raw_limits_are_no_longer_accepted(self, owned, patch, body):
        for who in ("owner", "admin"):
            r = patch(who, "sapp", body)
            assert r.status_code == 400
            assert r.json()["detail"] == "nothing_to_update"

    def test_owner_cannot_set_size(self, owned, patch):
        r = patch("owner", "sapp", {"size": "large"})
        assert r.status_code == 403
        assert r.json()["detail"] == "admin_required_for_app_size"


class TestInstanceDefaultResources:
    def _write_defaults(self, api_env, **defaults):
        import yaml

        from app import instance_config

        state = api_env["data_dir"] / "state"
        (state / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True, **defaults}}))
        instance_config._instance_config = None

    def test_unsized_app_reports_the_instance_default_and_follows_changes_live(self, owned, api_env):
        client = api_env["client"]
        headers = _auth(api_env["owner_pat"])
        body = client.get("/api/data-apps/sapp", headers=headers).json()
        assert (body["size"], body["resources"]) == ("small", {"memory": "1g", "cpus": 1.0})

        self._write_defaults(api_env, default_mem_limit="2g", default_cpus=2.0)
        body = client.get("/api/data-apps/sapp", headers=headers).json()
        assert (body["size"], body["resources"]) == ("medium", {"memory": "2g", "cpus": 2.0})

        self._write_defaults(api_env, default_mem_limit="3g", default_cpus=1.5)
        body = client.get("/api/data-apps/sapp", headers=headers).json()
        assert (body["size"], body["resources"]) == ("custom", {"memory": "3g", "cpus": 1.5})

    def test_deploy_spec_gets_the_instance_default(self, owned, api_env):
        from app.api.data_apps import _effective_config
        from src.data_apps.spec import build_container_spec
        from src.repositories import data_apps_repo

        self._write_defaults(api_env, default_mem_limit="2g")
        spec = build_container_spec(
            data_apps_repo().get_by_slug("sapp"), defaults=_effective_config(), data_dir=str(api_env["data_dir"])
        )
        assert spec["mem_limit"] == "2g"
