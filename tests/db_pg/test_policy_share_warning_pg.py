from __future__ import annotations

import json

import pytest

from tests.db_pg.test_access_policy_revisions_api_pg import _pg_client, _put, _register


def _seed_user(user_id: str = "owner1"):
    from src.repositories import users_repo

    users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)


def _group(name: str) -> str:
    from src.repositories import user_groups_repo

    return user_groups_repo().create(name=name, description="test", created_by="test")["id"]


def _share(slug: str, group_id: str) -> None:
    from src.repositories import resource_grants_repo

    resource_grants_repo().create(group_id=group_id, resource_type="data_app", resource_id=slug)


def _package(slug: str, table_id: str) -> str:
    from src.repositories import data_packages_repo

    package_id = data_packages_repo().create(
        name=slug, slug=slug, description=None, icon=None, color=None, created_by="test"
    )
    data_packages_repo().add_table(package_id, table_id, added_by="test")
    return package_id


def _app(
    slug: str,
    package_ids: list[str],
    identity: str = "owner",
    shared_with: str | None = None,
    repo_mode: str = "internal",
    state: str | None = None,
) -> str:
    from src.repositories import data_apps_repo

    _seed_user_once()
    app_id = data_apps_repo().create(slug=slug, name=slug, owner_user_id="owner1", repo_mode=repo_mode)
    if state:
        data_apps_repo().set_state(app_id, state)
    data_apps_repo().set_data_package_ids(slug, package_ids)
    data_apps_repo().set_data_identity(slug, identity)
    if shared_with:
        _share(slug, shared_with)
    return app_id


def _seed_user_once():
    from src.repositories import users_repo

    if not users_repo().get_by_id("owner1"):
        _seed_user()


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
    table_id = _register(client, token, name="warn_tbl", server_only=True)
    return client, token, table_id


def _risks(table_id: str) -> list[dict]:
    from src.data_apps.packages import broad_share_risks_for_table

    return broad_share_risks_for_table(table_id)


def test_owner_identity_shared_app_with_the_table_is_a_risk(env):
    _, _, table_id = env
    gid = _group("g-owner")
    pkg = _package("warn-pkg-a", table_id)
    _app("risky-app", [pkg], shared_with=gid)

    assert _risks(table_id) == [{"slug": "risky-app", "kind": "hosted", "group_ids": [gid], "package_ids": [pkg]}]


def test_viewer_identity_unshared_and_unrelated_apps_are_not_risks(env):
    _, _, table_id = env
    gid = _group("g-mix")
    pkg = _package("warn-pkg-b", table_id)
    other_table = "other_tbl"
    from src.repositories import table_registry_repo

    table_registry_repo().register(id=other_table, name=other_table, source_type="local", query_mode="local")
    other_pkg = _package("warn-pkg-c", other_table)
    _app("viewer-app", [pkg], identity="viewer", shared_with=gid)
    _app("private-app", [pkg])
    _app("unrelated-app", [other_pkg], shared_with=gid)
    _app("no-pkg-app", [], shared_with=gid)

    assert _risks(table_id) == []


def test_a_linked_app_is_reported_as_linked_not_hosted(env):
    _, _, table_id = env
    gid = _group("g-linked")
    pkg = _package("warn-pkg-l", table_id)
    _app("linked-app", [pkg], shared_with=gid, repo_mode="linked")

    assert _risks(table_id) == [{"slug": "linked-app", "kind": "linked", "group_ids": [gid], "package_ids": [pkg]}]


def test_hidden_linked_apps_and_drafts_are_not_reported(env):
    from src.repositories import data_apps_repo

    _, _, table_id = env
    gid = _group("g-hidden")
    pkg = _package("warn-pkg-h", table_id)
    _app("hidden-app", [pkg], shared_with=gid, repo_mode="linked", state="linked_hidden")
    parent_id = _app("parent-app", [pkg])
    draft_id = data_apps_repo().create_draft(
        parent_app_id=parent_id, slug="parent-app-draft", branch="d1", owner_user_id="owner1"
    )
    data_apps_repo().set_data_package_ids("parent-app-draft", [pkg])
    _share("parent-app-draft", gid)
    assert draft_id

    assert _risks(table_id) == []


def test_put_with_a_linked_app_does_not_prescribe_switching_identity(env):
    client, token, table_id = env
    gid = _group("g-put-linked")
    pkg = _package("warn-pkg-pl", table_id)
    _app("put-linked", [pkg], shared_with=gid, repo_mode="linked")

    r = _put(client, token, table_id, {"access_policy_sql": f"SELECT * FROM {table_id}", "access_policy_note": "rls"})

    assert r.status_code == 200, r.text
    body = r.json()
    assert [w["kind"] for w in body["data_app_share_warnings"]] == ["linked"]
    assert "data_identity='viewer'" not in body["hint"]
    assert "queries Agnes" in body["hint"]


def test_put_setting_a_policy_warns_and_audits(env):
    client, token, table_id = env
    gid = _group("g-put")
    pkg = _package("warn-pkg-d", table_id)
    _app("put-app", [pkg], shared_with=gid)

    r = _put(
        client,
        token,
        table_id,
        {"access_policy_sql": f"SELECT * FROM {table_id}", "access_policy_note": "rls"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["data_app_share_warnings"] == [
        {"slug": "put-app", "kind": "hosted", "group_ids": [gid], "package_ids": [pkg]}
    ]
    assert "hint" in body

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="data_app.broad_share_risk_on_policy", resource="data_app:put-app", limit=10)
    assert len(rows) == 1
    params = rows[0]["params"]
    params = json.loads(params) if isinstance(params, str) else params
    assert params["table_id"] == table_id
    assert params["kind"] == "hosted"
    assert params["package_ids"] == [pkg]
    assert params["group_ids"] == [gid]


def test_unchanged_or_cleared_policy_produces_no_warning(env):
    client, token, table_id = env
    gid = _group("g-clear")
    pkg = _package("warn-pkg-e", table_id)
    _app("clear-app", [pkg], shared_with=gid)
    body = {"access_policy_sql": f"SELECT * FROM {table_id}", "access_policy_note": "rls"}
    assert "data_app_share_warnings" in _put(client, token, table_id, body).json()

    again = _put(client, token, table_id, body).json()
    assert "data_app_share_warnings" not in again
    assert "hint" not in again

    cleared = _put(client, token, table_id, {"access_policy_sql": None}).json()
    assert "data_app_share_warnings" not in cleared


def test_lookup_failure_does_not_break_the_save(env, monkeypatch):
    client, token, table_id = env

    def boom(_table_id):
        raise RuntimeError("lookup failed")

    monkeypatch.setattr("src.data_apps.packages.broad_share_risks_for_table", boom)
    r = _put(
        client,
        token,
        table_id,
        {"access_policy_sql": f"SELECT * FROM {table_id}", "access_policy_note": "rls"},
    )
    assert r.status_code == 200, r.text
    assert "data_app_share_warnings" not in r.json()
    assert r.json()["data_app_share_check"] == "failed"
