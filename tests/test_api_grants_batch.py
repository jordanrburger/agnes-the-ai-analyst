from __future__ import annotations

import uuid

import pytest

from src.repositories import (
    data_apps_repo,
    data_packages_repo,
    marketplace_registry_repo,
    resource_grants_repo,
    user_groups_repo,
)


def _group() -> str:
    g = user_groups_repo().create(name=f"G{uuid.uuid4().hex[:8]}", description="", created_by="test")
    return g["id"] if isinstance(g, dict) else g


def _package() -> str:
    slug = f"p-{uuid.uuid4().hex[:8]}"
    return data_packages_repo().create(name=slug, slug=slug, description=None, icon=None, color=None, created_by="test")


def _post(seeded_app, items):
    return seeded_app["client"].post(
        "/api/admin/grants:batch",
        json={"items": items},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )


def _create(gid, pid, **extra):
    return {"op": "create", "group_id": gid, "resource_type": "data_package", "resource_id": pid, **extra}


def test_batch_creates_and_deletes_together(seeded_app):
    gid = _group()
    keep, add_a, add_b = _package(), _package(), _package()
    old = resource_grants_repo().create(group_id=gid, resource_type="data_package", resource_id=keep)

    r = _post(
        seeded_app,
        [_create(gid, add_a), _create(gid, add_b, requirement="required"), {"op": "delete", "grant_id": old}],
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert {g["resource_id"]: g["requirement"] for g in body["created"]} == {add_a: "available", add_b: "required"}
    assert body["deleted"] == [old]
    held = {g["resource_id"] for g in resource_grants_repo().list_all(group_id=gid)}
    assert held == {add_a, add_b}


def test_one_refused_item_writes_nothing(seeded_app):
    gid = _group()
    pid, existing = _package(), _package()
    old = resource_grants_repo().create(group_id=gid, resource_type="data_package", resource_id=existing)

    r = _post(
        seeded_app,
        [
            _create(gid, pid),
            {"op": "delete", "grant_id": old},
            _create(gid, existing),
            _create(str(uuid.uuid4()), pid),
            {"op": "delete", "grant_id": str(uuid.uuid4())},
        ],
    )

    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "grant_batch_refused"
    assert [(i["index"], i["status"], i["error"]) for i in detail["items"]] == [
        (2, 409, "grant_exists"),
        (3, 404, "not_found"),
        (4, 404, "not_found"),
    ]
    held = {g["id"]: g["resource_id"] for g in resource_grants_repo().list_all(group_id=gid)}
    assert held == {old: existing}


def test_an_item_repeated_in_the_batch_is_refused(seeded_app):
    gid, pid = _group(), _package()

    r = _post(seeded_app, [_create(gid, pid), _create(gid, pid)])

    assert r.status_code == 422, r.text
    assert [(i["index"], i["error"]) for i in r.json()["detail"]["items"]] == [(1, "duplicate_in_batch")]
    assert resource_grants_repo().list_all(group_id=gid) == []


def _single(seeded_app, gid, resource_type, resource_id):
    return seeded_app["client"].post(
        "/api/admin/grants",
        json={"group_id": gid, "resource_type": resource_type, "resource_id": resource_id},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )


def _marketplace() -> str:
    mid = f"mk-{uuid.uuid4().hex[:8]}"
    marketplace_registry_repo().register(id=mid, name=mid, url="https://example.invalid/repo.git")
    return mid


def _data_app() -> str:
    slug = f"app-{uuid.uuid4().hex[:8]}"
    data_apps_repo().create(slug=slug, name=slug, owner_user_id="test")
    return slug


@pytest.mark.parametrize(
    ("resource_type", "make_id", "status"),
    [
        ("marketplace_plugin", lambda: f"nope-{uuid.uuid4().hex[:8]}/alpha", 404),
        ("marketplace_plugin", lambda: _marketplace(), 404),
        ("marketplace_plugin", lambda: f"{_marketplace()}//alpha", 404),
        ("marketplace_plugin", lambda: f"{_marketplace()}/unsynced", 201),
        ("data_app", lambda: "no-such-app", 404),
        ("data_app", lambda: _data_app(), 201),
        ("slack_channel", lambda: "#sales", 404),
        ("slack_channel", lambda: "D0123ABCD", 404),
        ("slack_channel", lambda: "C0123ABCD", 201),
    ],
)
def test_grant_ids_of_marketplace_plugin_data_app_and_slack_channel_are_checked(
    seeded_app, resource_type, make_id, status
):
    gid, rid = _group(), make_id()

    r = _single(seeded_app, gid, resource_type, rid)

    assert r.status_code == status, r.text
    if status == 404:
        assert r.json()["detail"]["error"] == "resource_not_found"
        assert resource_grants_repo().list_all(group_id=gid) == []


def test_batch_with_unknown_marketplace_data_app_and_slack_channel_writes_nothing(seeded_app):
    gid = _group()
    items = [
        {"op": "create", "group_id": gid, "resource_type": "marketplace_plugin", "resource_id": "nope/alpha"},
        {"op": "create", "group_id": gid, "resource_type": "data_app", "resource_id": "no-such-app"},
        {"op": "create", "group_id": gid, "resource_type": "slack_channel", "resource_id": "#sales"},
        {
            "op": "create",
            "group_id": gid,
            "resource_type": "marketplace_plugin",
            "resource_id": f"{_marketplace()}//alpha",
        },
    ]

    r = _post(seeded_app, items)

    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "grant_batch_refused"
    assert [(i["index"], i["status"], i["error"]) for i in detail["items"]] == [
        (0, 404, "resource_not_found"),
        (1, 404, "resource_not_found"),
        (2, 404, "resource_not_found"),
        (3, 404, "resource_not_found"),
    ]
    assert resource_grants_repo().list_all(group_id=gid) == []
