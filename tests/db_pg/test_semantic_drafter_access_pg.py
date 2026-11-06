from __future__ import annotations

import pytest

from app.chat.manager import set_current_chat_manager
from tests.db_pg.test_semantic_autodraft_sweep_pg import _auth, _patch_run_one_shot, _register_uncovered

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


@pytest.fixture
def drafter_access_on(monkeypatch):
    from app import switches

    original = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "semantic_drafter_access" else original(name)
    )


@pytest.fixture
def chat_manager():
    set_current_chat_manager(object())
    yield
    set_current_chat_manager(None)


def _package_holding(*table_ids: str, slug: str) -> str:
    from src.repositories import data_packages_repo

    packages = data_packages_repo()
    package_id = packages.create(name=slug, slug=slug, description=None, icon=None, color=None, created_by="test")
    for table_id in table_ids:
        packages.add_table(package_id, table_id, added_by="test")
    return package_id


def _coverage(client, token) -> dict[str, dict]:
    response = client.get("/api/admin/semantic-coverage", headers=_auth(token))
    assert response.status_code == 200, response.text
    return {row["id"]: row for row in response.json()["tables"]}


def test_coverage_marks_tables_the_drafter_cannot_read(state_backend, seeded_app_both, drafter_access_on):
    _register_uncovered("in_package")
    _register_uncovered("in_no_package")
    package_id = _package_holding("in_package", slug="sales")

    rows = _coverage(seeded_app_both["client"], seeded_app_both["admin_token"])

    assert rows["in_package"]["drafter_access"] == {
        "reason": "package_not_granted",
        "package": {"id": package_id, "name": "sales", "table_count": 1},
    }
    assert rows["in_no_package"]["drafter_access"] == {"reason": "not_in_a_data_package", "package": None}


def test_grant_picks_the_smallest_package_and_the_next_sweep_drafts_the_table(
    state_backend, seeded_app_both, drafter_access_on, chat_manager, monkeypatch
):
    _register_uncovered("orders")
    _register_uncovered("customers")
    _package_holding("orders", "customers", slug="everything")
    small = _package_holding("orders", slug="orders-only")
    client, token = seeded_app_both["client"], seeded_app_both["admin_token"]

    response = client.post(
        "/api/admin/semantic-coverage/drafter-access", json={"table_ids": ["orders"]}, headers=_auth(token)
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "granted": [{"package_id": small, "package_name": "orders-only", "table_ids": ["orders"]}],
        "not_in_a_data_package": [],
    }
    rows = _coverage(client, token)
    assert rows["orders"]["drafter_access"] is None
    assert rows["customers"]["drafter_access"]["reason"] == "package_not_granted"

    calls = _patch_run_one_shot(monkeypatch)
    sweep = client.post("/api/admin/semantic-auto-draft-sweep", headers=_auth(token)).json()
    assert sweep["unreadable"] == 1
    assert ["orders" in call["prompt"] for call in calls] == [True]


def test_grant_is_audited(state_backend, seeded_app_both, drafter_access_on):
    _register_uncovered("orders")
    package_id = _package_holding("orders", slug="orders-only")
    client, token = seeded_app_both["client"], seeded_app_both["admin_token"]

    client.post("/api/admin/semantic-coverage/drafter-access", json={"table_ids": ["orders"]}, headers=_auth(token))

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="semantic_drafter.access_grant")
    assert [row["params"]["package_ids"] for row in rows] == [[package_id]]


def test_grant_route_is_admin_only(state_backend, seeded_app_both, drafter_access_on):
    response = seeded_app_both["client"].post(
        "/api/admin/semantic-coverage/drafter-access",
        json={"table_ids": ["orders"]},
        headers=_auth(seeded_app_both["analyst_token"]),
    )
    assert response.status_code == 403


def test_grant_upgrades_an_available_grant_to_required(state_backend, seeded_app_both, drafter_access_on):
    from src.repositories import resource_grants_repo, user_groups_repo
    from src.semantic_drafter_access import DRAFTER_GROUP, DRAFTER_GROUP_DESCRIPTION

    _register_uncovered("orders")
    package_id = _package_holding("orders", slug="orders-only")
    group = user_groups_repo().ensure_system(DRAFTER_GROUP, DRAFTER_GROUP_DESCRIPTION)
    resource_grants_repo().create(group["id"], "data_package", package_id, requirement="available")
    client, token = seeded_app_both["client"], seeded_app_both["admin_token"]

    client.post("/api/admin/semantic-coverage/drafter-access", json={"table_ids": ["orders"]}, headers=_auth(token))

    grants = [
        grant
        for grant in resource_grants_repo().list_all(resource_type="data_package")
        if grant["group_id"] == group["id"] and grant["resource_id"] == package_id
    ]
    assert [grant["requirement"] for grant in grants] == ["required"]


def test_grant_refuses_a_drafter_group_with_other_members(state_backend, seeded_app_both, drafter_access_on):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.semantic_drafter_access import DRAFTER_GROUP, DRAFTER_GROUP_DESCRIPTION

    _register_uncovered("orders")
    _package_holding("orders", slug="orders-only")
    group = user_groups_repo().ensure_system(DRAFTER_GROUP, DRAFTER_GROUP_DESCRIPTION)
    user_group_members_repo().add_member("analyst1", group["id"], source="admin")
    client, token = seeded_app_both["client"], seeded_app_both["admin_token"]

    response = client.post(
        "/api/admin/semantic-coverage/drafter-access", json={"table_ids": ["orders"]}, headers=_auth(token)
    )

    assert response.status_code == 409
    assert resource_grants_repo().list_all(resource_type="data_package") == []


def test_grants_to_the_drafter_group_are_not_sharing_in_the_setup_chain(
    state_backend, seeded_app_both, drafter_access_on
):
    from app.services.admin_dashboard import _area_access
    from src.repositories import resource_grants_repo, user_groups_repo
    from src.semantic_drafter_access import DRAFTER_GROUP, DRAFTER_GROUP_DESCRIPTION

    _register_uncovered("orders")
    package_id = _package_holding("orders", slug="orders-only")
    group = user_groups_repo().ensure_system(DRAFTER_GROUP, DRAFTER_GROUP_DESCRIPTION)
    resource_grants_repo().create(group["id"], "data_package", package_id, requirement="available")
    client, token = seeded_app_both["client"], seeded_app_both["admin_token"]

    client.post("/api/admin/semantic-coverage/drafter-access", json={"table_ids": ["orders"]}, headers=_auth(token))

    assert _area_access()["shared"] == 0


def test_an_ordinary_group_named_like_the_drafter_group_still_counts_as_sharing(
    state_backend, seeded_app_both, drafter_access_on
):
    from app.services.admin_dashboard import _area_access
    from src.repositories import resource_grants_repo, user_groups_repo
    from src.semantic_drafter_access import DRAFTER_GROUP

    package_id = _package_holding(slug="orders-only")
    group = user_groups_repo().create(name=DRAFTER_GROUP, description=None, created_by="admin")
    resource_grants_repo().create(group["id"], "data_package", package_id)

    assert _area_access()["shared"] == 1
