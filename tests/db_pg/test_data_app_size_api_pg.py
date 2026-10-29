from __future__ import annotations

import pytest
import yaml

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(state_backend, seeded_app_both):
    from app import instance_config

    state_dir = seeded_app_both["data_dir"] / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True}}))
    instance_config._instance_config = None

    from src.repositories import (
        data_apps_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users_repo().create(id="owner1", email="owner@test.local", name="Owner")
    authors = user_groups_repo().create(name="App authors", description="test")
    user_group_members_repo().add_member("owner1", authors["id"], source="system_seed")
    resource_grants_repo().create(
        group_id=authors["id"], resource_type="data_app_authoring", resource_id="data_app_authoring"
    )
    data_apps_repo().create(slug="sized", name="Sized", owner_user_id="owner1")
    return {
        **seeded_app_both,
        "backend": state_backend,
        "owner_token": create_access_token("owner1", "owner@test.local"),
    }


def _patch(env, who, body, slug="sized"):
    return env["client"].patch(f"/api/data-apps/{slug}", json=body, headers=_auth(env[f"{who}_token"]))


def _get(env, who, slug="sized"):
    return env["client"].get(f"/api/data-apps/{slug}", headers=_auth(env[f"{who}_token"]))


def _pg_only(env):
    if env["backend"] != "pg":
        pytest.skip("size is a Postgres-only column")


def test_get_reports_the_default_class_for_everyone(env):
    for who in ("owner", "admin"):
        body = _get(env, who).json()
        assert body["size"] == "small"
        assert body["resources"] == {"memory": "1g", "cpus": 1.0}


def test_owner_cannot_set_size(env):
    r = _patch(env, "owner", {"size": "large"})
    assert r.status_code == 403
    assert r.json()["detail"] == "admin_required_for_app_size"


def test_owner_gets_403_even_for_an_unknown_name(env):
    assert _patch(env, "owner", {"size": "gigantic"}).status_code == 403


def test_admin_unknown_size_is_422_and_lists_the_names(env):
    r = _patch(env, "admin", {"size": "gigantic"})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["error"] == "invalid_app_size"
    assert detail["valid_sizes"] == ["xsmall", "small", "medium", "large"]


def test_admin_sets_size_and_everyone_reads_it(env):
    _pg_only(env)
    r = _patch(env, "admin", {"size": "large"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["size"] == "large"
    assert body["resources"] == {"memory": "4g", "cpus": 4.0}
    assert body["redeploy_required_fields"] == ["size"]
    assert body["redeploy_required"] is False
    assert _get(env, "owner").json()["size"] == "large"
    assert _get(env, "owner").json()["resources"] == {"memory": "4g", "cpus": 4.0}


def test_size_change_on_a_running_app_requires_redeploy(env):
    _pg_only(env)
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug("sized")
    data_apps_repo().set_state(row["id"], "running")
    body = _patch(env, "admin", {"size": "medium"}).json()
    assert body["redeploy_required"] is True
    assert body["redeploy_required_fields"] == ["size"]


def test_resending_the_current_size_needs_no_redeploy(env):
    _pg_only(env)
    _patch(env, "admin", {"size": "medium"})
    body = _patch(env, "admin", {"size": "medium"}).json()
    assert body["redeploy_required_fields"] == []


def test_setting_the_default_on_an_unsized_app_changes_no_resources(env):
    _pg_only(env)
    body = _patch(env, "admin", {"size": "small"}).json()
    assert body["size"] == "small"
    assert body["redeploy_required_fields"] == []


def test_size_override_replaces_legacy_raw_limits(env):
    _pg_only(env)
    from src.repositories import data_apps_repo

    row = data_apps_repo().get_by_slug("sized")
    data_apps_repo().update(row["id"], mem_limit="3g", cpu_limit="1.5")
    legacy = _get(env, "owner").json()
    assert legacy["size"] == "custom"
    assert legacy["resources"] == {"memory": "3g", "cpus": 1.5}
    body = _patch(env, "admin", {"size": "medium"}).json()
    assert body["size"] == "medium"
    assert body["redeploy_required_fields"] == ["size"]


def test_audit_records_old_and_new_size(env):
    _pg_only(env)
    from src.repositories import audit_repo

    _patch(env, "admin", {"size": "xsmall"})
    rows = audit_repo().query(action="data_app.settings_update", limit=5)
    assert rows
    dumped = str(rows[0])
    assert "xsmall" in dumped
    assert "small" in dumped


def test_admin_on_duckdb_gets_a_typed_501(env):
    if env["backend"] == "pg":
        pytest.skip("duckdb-only assertion")
    r = _patch(env, "admin", {"size": "large"})
    assert r.status_code == 501
    assert r.json()["error"] == "requires_postgres_backend"


@pytest.mark.parametrize("field,value", [("mem_limit", "2g"), ("cpus", 2.0)])
def test_patch_no_longer_takes_raw_limits(env, field, value):
    r = _patch(env, "admin", {field: value})
    assert r.status_code == 400
    assert r.json()["detail"] == "nothing_to_update"


def test_create_without_size_is_allowed_for_an_author(env):
    r = env["client"].post("/api/data-apps", json={"slug": "plain", "name": "P"}, headers=_auth(env["owner_token"]))
    assert r.status_code == 201, r.text
    assert _get(env, "owner", "plain").json()["size"] == "small"


def test_create_with_the_default_size_is_allowed_for_an_author(env):
    r = env["client"].post(
        "/api/data-apps", json={"slug": "dflt", "name": "D", "size": "small"}, headers=_auth(env["owner_token"])
    )
    assert r.status_code == 201, r.text


def test_create_with_a_larger_size_is_admin_only(env):
    r = env["client"].post(
        "/api/data-apps", json={"slug": "big", "name": "B", "size": "large"}, headers=_auth(env["owner_token"])
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "admin_required_for_app_size"
    assert _get(env, "admin", "big").status_code == 404


def test_admin_create_with_unknown_size_is_422(env):
    r = env["client"].post(
        "/api/data-apps", json={"slug": "odd", "name": "O", "size": "gigantic"}, headers=_auth(env["admin_token"])
    )
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "invalid_app_size"


def test_admin_create_with_size(env):
    _pg_only(env)
    r = env["client"].post(
        "/api/data-apps", json={"slug": "big", "name": "B", "size": "medium"}, headers=_auth(env["admin_token"])
    )
    assert r.status_code == 201, r.text
    body = _get(env, "admin", "big").json()
    assert body["size"] == "medium"
    assert body["resources"] == {"memory": "2g", "cpus": 2.0}


def test_linked_create_refuses_size(env):
    r = env["client"].post(
        "/api/data-apps",
        json={
            "slug": "lnk",
            "name": "L",
            "repo_mode": "linked",
            "external_url": "https://example.com/x",
            "size": "large",
        },
        headers=_auth(env["admin_token"]),
    )
    assert r.status_code == 400
    assert "size" in r.json()["detail"]


def test_deploy_bakes_the_size_into_the_container(env, monkeypatch):
    _pg_only(env)
    import subprocess
    import uuid

    import app.api.data_apps as data_apps_api
    from src.data_apps.git_repos import init_app_repo

    calls = []

    class _Runner:
        def up(self, slug, spec, config_json):
            calls.append(spec)
            return {"container": "running", "ready": True}

        def status(self, slug):
            return {"container": "running", "ready": True}

        def logs(self, slug, tail=200):
            return ""

    monkeypatch.setattr(data_apps_api, "_runner", lambda: _Runner())
    _patch(env, "admin", {"size": "large"})
    repo_dir = init_app_repo("sized")
    work = env["data_dir"] / f"work-{uuid.uuid4().hex[:8]}"
    subprocess.run(["git", "clone", str(repo_dir), str(work)], check=True, capture_output=True)
    (work / "app.txt").write_text("one")
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "one"],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)
    r = env["client"].post("/api/data-apps/sized/deploy", json={}, headers=_auth(env["admin_token"]))
    assert r.status_code == 200, r.text
    assert (calls[-1]["mem_limit"], calls[-1]["cpus"]) == ("4g", 4.0)
