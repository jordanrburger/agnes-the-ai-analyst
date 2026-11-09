"""Tests for Task E — hosted-data-app tables → owner/admin read access.

A data app's declared table becomes a ``table_registry`` row with
``source_type='data_app'`` and ``bucket=<app_id>`` (see
``docs/superpowers/specs/2026-09-09-app-owned-tables-*``). Access is
OWNER ∪ ADMIN only — a ``resource_grants`` row on ``(data_app, <slug>)``
means "may open the app", not "may read every respondent's answers", so it
must NOT extend table access. Wider sharing still works through the
existing data-package path. These tests pin that behaviour in
``src.rbac.can_access_table`` / ``get_accessible_tables`` and the
``/catalog/t/{id}`` web fallback, mirroring
``tests/test_rbac_uploaded_table.py`` for the collection-derived case.
"""

from __future__ import annotations

import pytest

from tests._page_refusal import refused_with


@pytest.fixture
def setup_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.db import SYSTEM_ADMIN_GROUP, get_system_db
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="admin1", email="admin@test.com", name="Admin")
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")

    admin_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()[0]
    UserGroupMembersRepository(conn).add_member("admin1", admin_gid, source="system_seed")

    # other1 ∈ analysts (a non-admin group we can later grant the data app to).
    analysts = UserGroupsRepository(conn).create(name="analysts", description="test group", created_by="test")
    UserGroupMembersRepository(conn).add_member("other1", analysts["id"], source="admin", added_by="test")

    # A data app owned by owner1, plus its declared table.
    from src.repositories import data_apps_repo, table_registry_repo

    app_id = data_apps_repo().create(slug="survey", name="Survey", owner_user_id="owner1")
    table_id = "app_survey_answers"
    table_registry_repo().register(
        id=table_id,
        name=table_id,
        registered_by="owner1",
        source_type="data_app",
        bucket=app_id,
        query_mode="local",
        server_only=True,
    )

    return {
        "conn": conn,
        "app_id": app_id,
        "app_slug": "survey",
        "table_id": table_id,
        "analysts_gid": analysts["id"],
    }


def _u(uid):
    return {"id": uid}


def test_owner_can_access_app_table(setup_db):
    from src.rbac import can_access_table

    assert can_access_table(_u("owner1"), setup_db["table_id"], setup_db["conn"]) is True


def test_other_cannot_access_app_table(setup_db):
    from src.rbac import can_access_table

    assert can_access_table(_u("other1"), setup_db["table_id"], setup_db["conn"]) is False


def test_admin_can_access_app_table(setup_db):
    from src.rbac import can_access_table

    assert can_access_table(_u("admin1"), setup_db["table_id"], setup_db["conn"]) is True


def test_owner_sees_app_table_in_accessible_list(setup_db):
    from src.rbac import get_accessible_tables

    tables = get_accessible_tables(_u("owner1"), setup_db["conn"])
    assert setup_db["table_id"] in tables


def test_other_does_not_see_app_table_in_accessible_list(setup_db):
    from src.rbac import get_accessible_tables

    tables = get_accessible_tables(_u("other1"), setup_db["conn"])
    assert setup_db["table_id"] not in tables


def test_admin_accessible_tables_is_none(setup_db):
    """Named positive control: admin's get_accessible_tables is the ``None``
    "all" sentinel, never a concrete list padded with app-owned tables."""
    from src.rbac import get_accessible_tables

    assert get_accessible_tables(_u("admin1"), setup_db["conn"]) is None


def test_stack_scoped_admin_keeps_the_tables_of_the_apps_they_own(setup_db):
    """An admin on a ``surface='stack'`` PAT has god mode bypassed on purpose;
    that must narrow them to ownership like any analyst — NOT to nothing.
    (Devin review on #2397, round 7: the admin `None` sentinel used to be
    converted into an empty owned-app set on this path.)"""
    from src.rbac import can_access_table, get_accessible_tables
    from src.repositories import data_apps_repo, table_registry_repo

    own_app = data_apps_repo().create(slug="adminapp", name="Admin App", owner_user_id="admin1")
    table_registry_repo().register(
        id="app_adminapp_notes",
        name="app_adminapp_notes",
        registered_by="admin1",
        source_type="data_app",
        bucket=own_app,
        query_mode="local",
        server_only=True,
    )
    stack_admin = {"id": "admin1", "credential_surface": "stack"}

    visible = get_accessible_tables(stack_admin, setup_db["conn"])
    assert visible is not None, "stack-scoped: never the all-access sentinel"
    assert "app_adminapp_notes" in visible, "…but the admin's OWN app tables stay visible"
    assert setup_db["table_id"] not in visible, "another owner's app table is not (no package grant)"
    assert can_access_table(stack_admin, "app_adminapp_notes", setup_db["conn"]) is True
    assert can_access_table(stack_admin, setup_db["table_id"], setup_db["conn"]) is False


def test_data_app_grant_does_not_grant_table_access(setup_db):
    """Decision under test: a (data_app, <slug>) grant means "may open the
    app", NOT "may read every respondent's answers" — a grantee stays
    denied on the underlying table."""
    from app.resource_types import ResourceType
    from src.rbac import can_access_table, get_accessible_tables
    from src.repositories.resource_grants import ResourceGrantsRepository

    ResourceGrantsRepository(setup_db["conn"]).create(
        group_id=setup_db["analysts_gid"],
        resource_type=ResourceType.DATA_APP.value,
        resource_id=setup_db["app_slug"],
        assigned_by="admin1",
    )

    assert can_access_table(_u("other1"), setup_db["table_id"], setup_db["conn"]) is False
    assert setup_db["table_id"] not in get_accessible_tables(_u("other1"), setup_db["conn"])


def test_data_package_membership_still_grants_access(setup_db):
    """The existing data-package sharing path must keep working for an
    app-owned table — this is the sanctioned way to widen access beyond
    owner/admin."""
    from app.resource_types import ResourceType
    from src.rbac import can_access_table, get_accessible_tables
    from src.repositories import data_packages_repo
    from src.repositories.resource_grants import ResourceGrantsRepository

    conn = setup_db["conn"]
    # Sanity: other1 has no ownership/grant path, so today they are denied.
    assert can_access_table(_u("other1"), setup_db["table_id"], conn) is False

    pkg_id = data_packages_repo().create(
        name="Survey answers",
        slug="survey-answers",
        description="App-owned survey answers",
        icon=None,
        color=None,
        created_by="admin1",
    )
    data_packages_repo().add_table(pkg_id, setup_db["table_id"], added_by="admin1")
    ResourceGrantsRepository(conn).create(
        group_id=setup_db["analysts_gid"],
        resource_type=ResourceType.DATA_PACKAGE.value,
        resource_id=pkg_id,
        assigned_by="admin1",
        requirement="required",
    )

    assert can_access_table(_u("other1"), setup_db["table_id"], conn) is True
    assert setup_db["table_id"] in get_accessible_tables(_u("other1"), conn)


# --- Web route: /catalog/t/{id} ---------------------------------------
#
# Uses `seeded_app` (never `create_app()` per test): `analyst1` (one of its
# four seeded role users, non-admin) is made the app owner; `viewer1` (also
# seeded, unrelated to the app) plays the stranger. `e2e_env` already gives
# each test its own DATA_DIR, so no manual monkeypatch is needed here.


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def app_table_web(seeded_app):
    from src.repositories import data_apps_repo, table_registry_repo

    app_id = data_apps_repo().create(slug="survey-web", name="Survey web", owner_user_id="analyst1")
    table_id = "app_survey_web_answers"
    table_registry_repo().register(
        id=table_id,
        name=table_id,
        registered_by="analyst1",
        source_type="data_app",
        bucket=app_id,
        query_mode="local",
        server_only=True,
    )

    return {**seeded_app, "table_id": table_id}


def test_catalog_route_allows_owner(app_table_web):
    c = app_table_web["client"]
    resp = c.get(f"/catalog/t/{app_table_web['table_id']}", headers=_auth(app_table_web["analyst_token"]))
    assert resp.status_code == 200


def test_catalog_route_denies_stranger(app_table_web):
    c = app_table_web["client"]
    assert (
        refused_with(c, f"/catalog/t/{app_table_web['table_id']}", headers=_auth(app_table_web["viewer_token"])) == 403
    )
