from __future__ import annotations

import httpx
import pytest

from tests.remote import _purge
from tests.remote._purge import PurgeError, purge

PREFIX = "rcqa-run1-"


def _response(method: str, path: str, status: int, body: object = None) -> httpx.Response:
    return httpx.Response(status, json=body, request=httpx.Request(method, "https://instance.example.com" + path))


class FakeAdmin:
    def __init__(self) -> None:
        self.packages = [
            {"id": "p1", "name": f"{PREFIX}sales"},
            {"id": "p2", "name": "rcqa-run10-sales"},
            {"id": "p3", "name": "Finance"},
        ]
        self.collections = [{"id": "c1", "name": f"{PREFIX}hr"}, {"id": "c2", "name": "Handbook"}]
        self.tokens = [
            {"id": "t1", "name": f"{PREFIX}analyst_a", "user_email": f"{PREFIX}analyst_a@example.com"},
            {"id": "t2", "name": "laptop", "user_email": f"{PREFIX}C3-viewer@example.com"},
            {"id": "t3", "name": f"{PREFIX}orphan", "user_email": None},
            {"id": "t4", "name": "ci", "user_email": "admin@example.com"},
            {"id": "t5", "name": f"{PREFIX}old", "user_email": None, "revoked_at": "2026-09-30T00:00:00Z"},
        ]
        self.users = [
            {"id": "u1", "email": f"{PREFIX}analyst_a@example.com"},
            {"id": "u2", "email": "someone-rcqa-run1-@example.com"},
            {"id": "u3", "email": "admin@example.com"},
        ]
        self.groups = [{"id": "g1", "name": f"{PREFIX}A"}, {"id": "g2", "name": "Everyone"}]
        self.deleted: list[str] = []
        self.refuse: set[str] = set()
        self.list_status = 200

    def get(self, path: str, params: dict | None = None, **kwargs) -> httpx.Response:
        if self.list_status != 200:
            return _response("GET", path, self.list_status, {"detail": "nope"})
        if path == _purge.PACKAGES_PATH:
            return _response("GET", path, 200, self.packages)
        if path == _purge.COLLECTIONS_PATH:
            return _response("GET", path, 200, {"items": self.collections})
        if path == _purge.ADMIN_TOKENS_PATH:
            return _response("GET", path, 200, self.tokens)
        if path == _purge.USERS_PATH:
            search = (params or {}).get("search", "")
            return _response("GET", path, 200, [u for u in self.users if search in u["email"]])
        if path == _purge.GROUPS_PATH:
            return _response("GET", path, 200, self.groups)
        raise AssertionError(f"unexpected GET {path}")

    def delete(self, path: str, **kwargs) -> httpx.Response:
        if path in self.refuse:
            return _response("DELETE", path, 409, {"detail": "conflict"})
        self.deleted.append(path)
        rid = path.split("?", 1)[0].rsplit("/", 1)[1]
        for rows in (self.packages, self.collections, self.users, self.groups):
            rows[:] = [row for row in rows if row["id"] != rid]
        for token in self.tokens:
            if token["id"] == rid:
                token["revoked_at"] = "2026-10-01T00:00:00Z"
        return _response("DELETE", path, 204)


def test_only_the_run_prefix_is_removed_in_dependency_order():
    admin = FakeAdmin()
    result = purge(admin, PREFIX)
    assert admin.deleted == [
        "/api/admin/data-packages/p1",
        "/api/collections/c1",
        "/auth/admin/tokens/t1",
        "/auth/admin/tokens/t2",
        "/auth/admin/tokens/t3",
        "/api/users/u1?hard=true",
        "/api/admin/groups/g1",
    ]
    assert result.failures == []
    assert result.leftovers == []
    assert len(result.removed) == 7


def test_a_refused_delete_is_reported_and_left_over():
    admin = FakeAdmin()
    admin.refuse.add("/api/admin/groups/g1")
    result = purge(admin, PREFIX)
    assert result.failures == [f"group {PREFIX}A (g1): DELETE /api/admin/groups/g1 status=409 detail='conflict'"]
    assert result.leftovers == [f"group {PREFIX}A (g1)"]


def test_an_instance_that_cannot_be_listed_stops_the_purge():
    admin = FakeAdmin()
    admin.list_status = 403
    with pytest.raises(PurgeError, match="cannot list"):
        purge(admin, PREFIX)
    assert admin.deleted == []


@pytest.mark.parametrize("prefix", ["rcqa-", "", "prod-"])
def test_a_prefix_that_is_not_a_run_is_refused(prefix):
    admin = FakeAdmin()
    with pytest.raises(PurgeError, match="refusing"):
        purge(admin, prefix)
    assert admin.deleted == []


def test_main_needs_an_explicit_run_id(monkeypatch, capsys):
    monkeypatch.setenv("AGNES_RC_URL", "https://instance.example.com")
    monkeypatch.setenv("AGNES_RC_TOKEN", "unused")
    monkeypatch.delenv("AGNES_RC_RUN_ID", raising=False)
    assert _purge.main([]) == _purge.EXIT_UNUSABLE
    assert "AGNES_RC_RUN_ID must name the run" in capsys.readouterr().err


def test_main_needs_an_instance(monkeypatch, capsys):
    monkeypatch.delenv("AGNES_RC_URL", raising=False)
    monkeypatch.delenv("AGNES_RC_TOKEN", raising=False)
    monkeypatch.setenv("AGNES_RC_RUN_ID", "run1")
    assert _purge.main([]) == _purge.EXIT_UNUSABLE
    assert "AGNES_RC_URL" in capsys.readouterr().err
