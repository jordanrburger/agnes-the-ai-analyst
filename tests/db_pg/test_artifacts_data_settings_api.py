"""``GET/PUT /api/artifacts/{id}/data-settings``, ``GET .../data`` and
``POST .../data/refresh`` (Task 4, spec §2.1/§2.3/§6).

Postgres-only by necessity — every ``artifacts*``/``artifact_data`` table
is PG-only (A3 ratchet); ``seeded_app_both`` skips the DuckDB side, which
gets its own typed-501 pin in ``tests/test_artifacts_api.py``.
"""

from __future__ import annotations

import pytest

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_store(monkeypatch) -> FakeObjectStore:
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch, fake_store):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")


def _service_account(admin_headers, client, group_ids):
    r = client.post("/api/admin/service-accounts", json={"name": "svc", "slug": "svc-1"}, headers=admin_headers)
    assert r.status_code == 201, r.text
    account_id = r.json()["id"]
    r2 = client.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": group_ids},
        headers=admin_headers,
    )
    assert r2.status_code == 200, r2.text
    return account_id


def _owners_group() -> str:
    """A group the artifact owner (``analyst1``) is in: the backing account's
    audience must cover the owner, who reads the artifact with no grant."""
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="owners")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")
    return group["id"]


def test_data_settings_roundtrip(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok, admin_tok = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()

    r = c.get(f"/api/artifacts/{pub['id']}/data-settings", headers=tok)
    assert r.status_code == 200 and r.json()["data_mode"] == "none"

    account_id = _service_account(admin_tok, c, [_owners_group()])
    r2 = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["data_mode"] == "shared"
    assert r2.json()["share_generation"] >= 1


def test_data_settings_shared_needs_audience_coverage(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok, admin_tok = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()

    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="sales-team")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")

    r = c.put(
        "/api/sharing/artifact/" + pub["id"],
        json={"group_ids": [group["id"]]},
        headers=tok,
    )
    assert r.status_code == 200, r.text

    account_id = _service_account(admin_tok, c, [])  # empty audience
    r2 = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert r2.status_code == 409
    assert r2.json()["detail"]["error"] == "audience_exceeded"

    # Widen the audience — now it's accepted.
    c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": [group["id"]]},
        headers=admin_tok,
    )
    r3 = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert r3.status_code == 200, r3.text


def test_get_data_manifest_and_refresh_enqueue(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()

    r = c.get(f"/api/artifacts/{pub['id']}/data", headers=tok)
    assert r.status_code == 200
    assert r.json()["mode"] == "none"
    assert r.json()["snapshots"] == {}

    # Same gate as the reader host: no live data, no refresh.
    r2 = c.post(f"/api/artifacts/{pub['id']}/data/refresh", headers=tok)
    assert r2.status_code == 409, r2.text
    assert r2.json()["detail"]["error"] == "data_disabled"


def test_shared_refresh_enqueues_once_then_honours_the_cadence(state_backend, seeded_app_both, fake_store, monkeypatch):
    _skip_unless_pg(state_backend)
    c, tok, admin_tok = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    # A refresh needs something to run: an artifact whose head has no
    # queries.json is refused (``data_disabled``), so publish one with a query.
    pub = c.post(
        "/api/artifacts",
        json={"markdown": "# Dash", "queries": [{"name": "revenue", "sql": "SELECT 1 AS n"}]},
        headers=tok,
    ).json()
    account_id = _service_account(admin_tok, c, [_owners_group()])
    assert (
        c.put(
            f"/api/artifacts/{pub['id']}/data-settings",
            json={"data_mode": "shared", "data_identity_user_id": account_id},
            headers=tok,
        ).status_code
        == 200
    )
    r = c.post(f"/api/artifacts/{pub['id']}/data/refresh", headers=tok)
    assert r.status_code == 202, r.text
    # A second call before the job runs dedupes onto it.
    r2 = c.post(f"/api/artifacts/{pub['id']}/data/refresh", headers=tok)
    assert r2.status_code == 202
    assert r2.json()["job_id"] == r.json()["job_id"]

    from datetime import UTC, datetime, timedelta

    from src.artifacts import live_data

    later = datetime.now(UTC) + timedelta(minutes=30)
    monkeypatch.setattr(live_data.LiveDataService, "next_allowed_at", lambda self, artifact, viewer=None: later)
    r3 = c.post(f"/api/artifacts/{pub['id']}/data/refresh", headers=tok)
    assert r3.status_code == 429, r3.text
    assert r3.json()["detail"]["error"] == "refresh_too_soon"
    assert r3.json()["detail"]["next_allowed_at"]


def test_main_origin_data_routes_refuse_outside_the_audience(state_backend, seeded_app_both, fake_store):
    """``GET /data`` and ``POST /data/refresh`` re-check the audience rule on
    every call, like the reader host's data token does."""
    _skip_unless_pg(state_backend)
    c, tok, admin_tok = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="audit-team")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")
    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()
    assert (
        c.put(f"/api/sharing/artifact/{pub['id']}", json={"group_ids": [group["id"]]}, headers=tok).status_code == 200
    )
    account_id = _service_account(admin_tok, c, [group["id"]])
    assert (
        c.put(
            f"/api/artifacts/{pub['id']}/data-settings",
            json={"data_mode": "shared", "data_identity_user_id": account_id},
            headers=tok,
        ).status_code
        == 200
    )
    assert c.get(f"/api/artifacts/{pub['id']}/data", headers=tok).status_code == 200

    # The admin narrows the account's audience: the data stops.
    c.put(f"/api/admin/service-accounts/{account_id}/artifact-audience", json={"group_ids": []}, headers=admin_tok)
    r = c.get(f"/api/artifacts/{pub['id']}/data", headers=tok)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "audience_exceeded"
    r2 = c.post(f"/api/artifacts/{pub['id']}/data/refresh", headers=tok)
    assert r2.status_code == 409, r2.text
    assert r2.json()["detail"]["error"] == "audience_exceeded"


def test_get_data_shows_sql_to_editors_only(state_backend, seeded_app_both, fake_store, monkeypatch):
    # The detail page's Data table expands a query to its SQL; the SQL is
    # returned only to someone who may manage the artifact.
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    queries = [{"name": "one", "sql": "SELECT 1 AS x", "description": "A constant"}]
    pub = c.post("/api/artifacts", json={"markdown": "# Dash", "queries": queries}, headers=tok).json()
    # Not an approved live-data author: viewer mode is refused, typed.
    r = c.put(f"/api/artifacts/{pub['id']}/data-settings", json={"data_mode": "viewer"}, headers=tok)
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["error"] == "viewer_data_author_not_approved"
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: True)
    r = c.put(f"/api/artifacts/{pub['id']}/data-settings", json={"data_mode": "viewer"}, headers=tok)
    assert r.status_code == 200, r.text

    view = c.get(f"/api/artifacts/{pub['id']}/data", headers=tok).json()
    assert [(q["name"], q.get("sql")) for q in view["queries"]] == [("one", "SELECT 1 AS x")]


def test_get_data_hides_sql_below_manage(monkeypatch):
    # Same route, a reader-level caller: the SQL key never appears. (A plain
    # ``def`` handler since review #9, so it is called directly.)
    from app.api import artifacts as api

    class _Live:
        def manifest_for(self, pub):
            return {"mode": "viewer", "queries": [{"name": "one"}]}

        def manifest(self, pub):  # pragma: no cover - must not be reached
            raise AssertionError("SQL looked up for a reader")

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: _Live())
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda pub, **kw: None)
    out = api.get_data(ctx=({"id": "u"}, {"id": "a", "data_mode": "viewer"}, "read"), svc=None)
    assert out["queries"] == [{"name": "one"}]


def test_viewer_query_route_hands_the_request_to_the_refresh(state_backend, seeded_app_both, fake_store, monkeypatch):
    _skip_unless_pg(state_backend)
    from app.auth.jwt import create_access_token
    from src.source_access.session_origin import request_chat_session_id

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    queries = [{"name": "one", "sql": "SELECT 1 AS x", "description": "A constant"}]
    pub = c.post("/api/artifacts", json={"markdown": "# Dash", "queries": queries}, headers=tok).json()
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: True)
    r = c.put(f"/api/artifacts/{pub['id']}/data-settings", json={"data_mode": "viewer"}, headers=tok)
    assert r.status_code == 200, r.text
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: None)

    seen: list = []

    class _Live:
        def snapshot(self, artifact, name, *, viewer=None):
            return None

        def manifest(self, artifact):
            return None

        def require_person_session(self, artifact, viewer, http_request):
            return None

        def refresh_viewer(self, artifact, *, viewer, http_request=None, join_running=True):
            seen.append(request_chat_session_id(http_request, viewer))
            return {"results": {"one": {"columns": ["x"], "rows": [[1]], "row_count": 1}}}

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: _Live())
    sandbox = create_access_token(
        "analyst1", "analyst@test.com", extra_claims={"scope": "chat", "chat_session_id": "sess_in_sandbox"}
    )
    for headers in (_auth(sandbox), tok):
        r = c.get(f"/api/artifacts/{pub['id']}/data/one", headers=headers)
        assert r.status_code == 200, r.text
    assert seen == ["sess_in_sandbox", None]


_FETCH_BUNDLE = {
    "schema": 1,
    "fetches": [
        {
            "name": "issues",
            "source": "linear",
            "tool": "list_issues",
            "arguments": {"limit": 50},
            "rows_path": "issues",
            "columns": [{"name": "id", "path": "id", "type": "VARCHAR"}],
        }
    ],
    "queries": [{"name": "issue_count", "over": "fetches", "sql": "SELECT count(*) AS n FROM issues"}],
}


def test_create_and_submit_take_the_object_form_with_fetches(state_backend, seeded_app_both, fake_store, monkeypatch):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    r = c.post("/api/artifacts", json={"markdown": "# Issues", "queries": _FETCH_BUNDLE}, headers=tok)
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "fetches_disabled"

    pub = c.post("/api/artifacts", json={"markdown": "# Issues"}, headers=tok).json()
    r = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"markdown": "# Issues v2", "base_version": 1, "queries": _FETCH_BUNDLE},
        headers=tok,
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "fetches_disabled"

    monkeypatch.setattr("src.artifacts.mcp_fetch_admission.enabled", lambda: True)
    r = c.post("/api/artifacts", json={"markdown": "# Issues", "queries": _FETCH_BUNDLE}, headers=tok)
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "fetch_tool_not_allowed"

    plain = [{"name": "one", "sql": "SELECT 1 AS x"}]
    r = c.post("/api/artifacts", json={"markdown": "# Plain", "queries": plain}, headers=tok)
    assert r.status_code == 201, r.text


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"schema": 1},
        {"schema": 1, "query": [{"name": "two", "sql": "SELECT 2"}]},
        {"fetchs": []},
        {"queries": False},
    ],
)
def test_a_malformed_queries_document_is_refused_and_keeps_the_existing_queries(
    state_backend, seeded_app_both, fake_store, monkeypatch, bad
):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    queries = [{"name": "one", "sql": "SELECT 1 AS x"}]
    pub = c.post("/api/artifacts", json={"markdown": "# Dash", "queries": queries}, headers=tok).json()

    r = c.post("/api/artifacts", json={"markdown": "# New", "queries": bad}, headers=tok)
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "invalid_queries"
    r = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"markdown": "# Dash v2", "base_version": 1, "queries": bad},
        headers=tok,
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "invalid_queries"

    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: True)
    assert (
        c.put(f"/api/artifacts/{pub['id']}/data-settings", json={"data_mode": "viewer"}, headers=tok).status_code == 200
    )
    view = c.get(f"/api/artifacts/{pub['id']}/data", headers=tok).json()
    assert [q["name"] for q in view["queries"]] == ["one"]


def test_version_locks_need_the_manage_level(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Dash", "instance_audience": "everyone"}, headers=owner).json()
    path = f"/api/artifacts/{pub['id']}/data-settings"
    unlocked = c.put(path, json={"certified_locks": {"big": False}}, headers=owner)
    assert unlocked.status_code == 200 and unlocked.json()["certified_locks"] == []
    assert c.put(path, json={"certified_locks": {"big": True}}, headers=owner).status_code == 422
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="reader1", email="reader@test.com", name="Reader")
    reader = _auth(create_access_token("reader1", "reader@test.com"))
    assert c.put(path, json={"certified_locks": {"big": False}}, headers=reader).status_code in (403, 404)
    body = {"markdown": "# Dash", "data_settings": {"certified_locks": {"big": True}}}
    assert c.post("/api/artifacts", json=body, headers=owner).status_code == 422
