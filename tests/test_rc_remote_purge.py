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
        self.artifacts = [
            {"id": "a1", "title": f"{PREFIX}lifecycle", "status": "draft", "owner_email": "admin@example.com"},
            {"id": "a2", "title": f"{PREFIX}render", "status": "trashed", "owner_email": "admin@example.com"},
            {"id": "a3", "title": "Q3 report", "status": "final", "owner_email": f"{PREFIX}analyst_a@example.com"},
            {"id": "a4", "title": "rcqa-run10-render", "status": "draft", "owner_email": "admin@example.com"},
        ]
        self.artifacts_response: tuple[int, object] | None = None
        self.deleted: list[str] = []
        self.refuse: set[str] = set()
        self.list_status = 200
        self.token_pages = 0
        self.artifact_pages = 0

    def get(self, path: str, params: dict | None = None, **kwargs) -> httpx.Response:
        if self.list_status != 200:
            return _response("GET", path, self.list_status, {"detail": "nope"})
        if path == _purge.PACKAGES_PATH:
            search = (params or {}).get("search", "")
            matching = [row for row in self.packages if search.lower() in row["name"].lower()]
            return _response("GET", path, 200, matching[: params["limit"]])
        if path == _purge.COLLECTIONS_PATH:
            return _response("GET", path, 200, {"items": self.collections})
        if path == _purge.ADMIN_TOKENS_PATH:
            offset, limit = params["offset"], params["limit"]
            self.token_pages += 1
            return _response("GET", path, 200, self.tokens[offset : offset + limit])
        if path == _purge.USERS_PATH:
            search = (params or {}).get("search", "")
            return _response("GET", path, 200, [u for u in self.users if search in u["email"]])
        if path == _purge.GROUPS_PATH:
            return _response("GET", path, 200, self.groups)
        if path == _purge.ARTIFACTS_PATH:
            assert params["view"] == "instance"
            if self.artifacts_response is not None:
                status, body = self.artifacts_response
                return _response("GET", path, status, body)
            offset, limit = params["offset"], params["limit"]
            self.artifact_pages += 1
            page = self.artifacts[offset : offset + limit]
            return _response("GET", path, 200, {"data": page, "total": len(self.artifacts)})
        raise AssertionError(f"unexpected GET {path}")

    def delete(self, path: str, **kwargs) -> httpx.Response:
        if path in self.refuse:
            return _response("DELETE", path, 409, {"detail": "conflict"})
        self.deleted.append(path)
        if path.startswith(f"{_purge.ARTIFACTS_PATH}/"):
            rid, _, action = path.removeprefix(f"{_purge.ARTIFACTS_PATH}/").partition("/")
            for artifact in self.artifacts:
                if artifact["id"] == rid and not action:
                    artifact["status"] = "trashed"
            if action == "purge":
                self.artifacts[:] = [a for a in self.artifacts if a["id"] != rid]
            return _response("DELETE", path, 204)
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
        "/api/artifacts/a1",
        "/api/artifacts/a1/purge",
        "/api/artifacts/a2/purge",
        "/api/artifacts/a3",
        "/api/artifacts/a3/purge",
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
    assert len(result.removed) == 10
    assert [a["id"] for a in admin.artifacts] == ["a4"]


@pytest.mark.parametrize(
    "status,body",
    [
        (404, {"detail": {"error": "artifacts_disabled"}}),
        (503, {"detail": {"error": "storage_unavailable", "message": "bucket unreachable"}}),
        (501, {"detail": "artifacts needs Postgres", "error": "requires_postgres_backend", "feature": "artifacts"}),
        (404, {"detail": "Page not found"}),
        (404, {"detail": "Not Found"}),
    ],
    ids=["flag-off", "storage-unavailable", "duckdb-backend", "older-release-catch-all", "route-not-mounted"],
)
def test_an_instance_without_artifacts_purges_the_rest(status, body):
    admin = FakeAdmin()
    admin.artifacts_response = (status, body)
    result = purge(admin, PREFIX)
    assert not any(path.startswith("/api/artifacts") for path in admin.deleted)
    assert "/api/users/u1?hard=true" in admin.deleted
    assert result.failures == []
    assert result.leftovers == []


@pytest.mark.parametrize(
    "status,body",
    [
        (500, {"detail": {"error": "internal"}}),
        (501, {"detail": "Not Implemented"}),
        (404, {"detail": {"error": "artifact_not_found"}}),
        (503, {"detail": "Service Unavailable"}),
        (403, {"detail": "admin_required"}),
        (404, None),
        (200, {"data": "not-a-list"}),
    ],
    ids=["500", "501-without-code", "404-other-code", "503-without-code", "403", "404-without-json", "malformed-200"],
)
def test_an_artifact_listing_error_stops_the_purge(status, body):
    admin = FakeAdmin()
    admin.artifacts_response = (status, body)
    with pytest.raises(PurgeError, match="cannot list /api/artifacts"):
        purge(admin, PREFIX)
    assert admin.deleted == []


def test_an_artifact_that_cannot_be_trashed_is_not_purged():
    admin = FakeAdmin()
    admin.refuse.add("/api/artifacts/a1")
    result = purge(admin, PREFIX)
    assert "/api/artifacts/a1/purge" not in admin.deleted
    assert result.failures == [
        f"artifact {PREFIX}lifecycle (a1): DELETE /api/artifacts/a1 status=409 detail='conflict'"
    ]
    assert result.leftovers == [f"artifact {PREFIX}lifecycle (a1)"]


def test_artifacts_past_the_first_page_are_purged(monkeypatch):
    monkeypatch.setattr(_purge, "ARTIFACTS_PAGE", 2)
    admin = FakeAdmin()
    result = purge(admin, PREFIX)
    assert "/api/artifacts/a3/purge" in admin.deleted
    assert result.leftovers == []
    assert admin.artifact_pages > 2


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


def test_tokens_past_the_first_page_are_revoked(monkeypatch):
    monkeypatch.setattr(_purge, "TOKENS_PAGE", 2)
    admin = FakeAdmin()
    admin.tokens = [{"id": f"o{i}", "name": "ci", "user_email": "admin@example.com"} for i in range(5)] + admin.tokens
    result = purge(admin, PREFIX)
    assert {"/auth/admin/tokens/t1", "/auth/admin/tokens/t2", "/auth/admin/tokens/t3"} <= set(admin.deleted)
    assert not any(path.startswith("/auth/admin/tokens/o") for path in admin.deleted)
    assert result.leftovers == []
    assert admin.token_pages > 2


def test_a_package_inventory_at_the_page_limit_stops_the_purge(monkeypatch):
    monkeypatch.setattr(_purge, "PACKAGES_LIMIT", 2)
    admin = FakeAdmin()
    admin.packages += [{"id": "p4", "name": f"{PREFIX}more"}, {"id": "p5", "name": f"{PREFIX}most"}]
    with pytest.raises(PurgeError, match="page limit"):
        purge(admin, PREFIX)
    assert admin.deleted == []


@pytest.mark.parametrize("prefix", ["rcqa-", "", "prod-", "rcqa-run1-b-", "rcqa-run_1-"])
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


def test_main_refuses_a_run_id_another_run_could_extend(monkeypatch, capsys):
    monkeypatch.setenv("AGNES_RC_URL", "https://instance.example.com")
    monkeypatch.setenv("AGNES_RC_TOKEN", "unused")
    monkeypatch.setenv("AGNES_RC_RUN_ID", "gh-1-1")
    assert _purge.main([]) == _purge.EXIT_UNUSABLE
    assert "letters and digits only" in capsys.readouterr().err


def test_main_needs_an_instance(monkeypatch, capsys):
    monkeypatch.delenv("AGNES_RC_URL", raising=False)
    monkeypatch.delenv("AGNES_RC_TOKEN", raising=False)
    monkeypatch.setenv("AGNES_RC_RUN_ID", "run1")
    assert _purge.main([]) == _purge.EXIT_UNUSABLE
    assert "AGNES_RC_URL" in capsys.readouterr().err
