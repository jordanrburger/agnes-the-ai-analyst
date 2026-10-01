from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.remote._artifacts import ARTIFACTS_PATH, SERVER_CONFIG_PATH, artifacts_flag_effective, create_artifact
from tests.remote._seed import SeedError

BASE_URL = "https://instance.example.com"


def _response(method: str, path: str, status: int, body: Any = None) -> httpx.Response:
    return httpx.Response(status, json=body, request=httpx.Request(method, BASE_URL + path))


class FakeClient:
    def __init__(self, get_status: int = 200, get_body: Any = None, delete_statuses: dict[str, int] | None = None):
        self.get_status = get_status
        self.get_body = get_body
        self.delete_statuses = delete_statuses or {}
        self.posts: list[tuple[str, dict]] = []
        self.deleted: list[str] = []

    def get(self, path: str, **kwargs: Any) -> httpx.Response:
        assert path == SERVER_CONFIG_PATH
        return _response("GET", path, self.get_status, self.get_body)

    def post(self, path: str, json: dict, **kwargs: Any) -> httpx.Response:
        self.posts.append((path, json))
        return _response("POST", path, 201, {"id": "art1", "head_version": 1})

    def delete(self, path: str, **kwargs: Any) -> httpx.Response:
        self.deleted.append(path)
        return _response("DELETE", path, self.delete_statuses.get(path, 204))


class FakeSeeder:
    def __init__(self, admin: FakeClient) -> None:
        self.admin = admin
        self.cleanups: list[tuple[str, Any]] = []

    def register_cleanup(self, label: str, action: Any) -> None:
        self.cleanups.append((label, action))


def _config(*flags: dict) -> dict:
    return {"feature_flags": [{"name": "graph", "effective": True}, *flags]}


@pytest.mark.parametrize("effective,expected", [(True, True), (False, False), (None, False)])
def test_the_flag_follows_the_effective_value(effective, expected):
    admin = FakeClient(get_body=_config({"name": "artifacts", "effective": effective}))
    assert artifacts_flag_effective(admin) is expected


def test_an_unreadable_server_config_skips():
    admin = FakeClient(get_status=403, get_body={"detail": "admin_required"})
    with pytest.raises(pytest.skip.Exception, match="cannot read the artifacts feature flag"):
        artifacts_flag_effective(admin)


def test_a_server_config_without_the_flag_skips():
    admin = FakeClient(get_body=_config())
    with pytest.raises(pytest.skip.Exception, match="lists no 'artifacts' feature flag"):
        artifacts_flag_effective(admin)


def test_a_created_artifact_is_shared_with_nobody_and_purged_by_the_admin():
    owner, admin = FakeClient(), FakeClient()
    seeder = FakeSeeder(admin)
    created = create_artifact(owner, seeder, "rcqa-run1-x", "# x")
    assert created["id"] == "art1"
    assert owner.posts == [
        (
            ARTIFACTS_PATH,
            {"title": "rcqa-run1-x", "markdown": "# x", "visibility": "instance", "instance_audience": "shared"},
        )
    ]
    [(label, action)] = seeder.cleanups
    assert label == "artifact rcqa-run1-x (art1)"
    action()
    assert admin.deleted == [f"{ARTIFACTS_PATH}/art1", f"{ARTIFACTS_PATH}/art1/purge"]
    assert owner.deleted == []


def test_cleanup_of_an_artifact_already_purged_succeeds():
    admin = FakeClient(delete_statuses={f"{ARTIFACTS_PATH}/art1": 404, f"{ARTIFACTS_PATH}/art1/purge": 404})
    seeder = FakeSeeder(admin)
    create_artifact(FakeClient(), seeder, "rcqa-run1-x", "# x")
    seeder.cleanups[0][1]()
    assert admin.deleted == [f"{ARTIFACTS_PATH}/art1", f"{ARTIFACTS_PATH}/art1/purge"]


def test_a_refused_cleanup_is_reported():
    admin = FakeClient(delete_statuses={f"{ARTIFACTS_PATH}/art1/purge": 409})
    seeder = FakeSeeder(admin)
    create_artifact(FakeClient(), seeder, "rcqa-run1-x", "# x")
    with pytest.raises(SeedError, match="status=409"):
        seeder.cleanups[0][1]()
