"""One PG-backed round trip through the reader host's ``/data`` routes.

``tests/test_artifacts_data_routes.py`` fakes the live-data service so it can
exercise the token and the gate cheaply; this file runs the REAL
:class:`~src.artifacts.live_data.LiveDataService` against Postgres (with a
``FakeObjectStore`` and a fake query runner, as every artifacts test does) and
drives it over HTTP. It is what proves the two halves meet: a shared refresh
stores a snapshot the route then serves, and a viewer refresh runs as the
person asking and is never stored.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.coordination.memory import MemoryCoordinationBackend
from tests.artifacts.fakes import FakeObjectStore

HOST = "hub.agnes.example.com"
BASE_URL = f"https://{HOST}"
OWNER = "artdata-owner"
READER = "artdata-reader"
SERVICE = "artdata-svc"
SHARE_GROUP = "grp-readers"

QUERIES = [{"name": "revenue", "sql": "SELECT 1 AS n FROM orders", "description": "money"}]


# -- doubles ---------------------------------------------------------------


@dataclass
class FakeResult:
    columns: list = field(default_factory=lambda: ["n"])
    rows: list = field(default_factory=lambda: [[1]])
    truncated: bool = False
    bytes_scanned: int | None = None


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def run(
        self, sql: str, *, user: dict, max_rows: int, timeout_s: int, shared_identity: bool = False, http_request=None
    ):
        self.calls.append({"sql": sql, "user": user})
        return FakeResult()


class FakeCache(MemoryCoordinationBackend):
    def __init__(self) -> None:
        super().__init__()
        self.values: dict[str, str] = {}

    def kv_set(self, key: str, value: str, ttl_s: int | None = None) -> None:
        self.values[key] = value

    def kv_get(self, key: str) -> str | None:
        return self.values.get(key)

    def kv_delete(self, key: str) -> str | None:
        return self.values.pop(key, None)


class FakeCatalog:
    def __init__(self) -> None:
        self.reads = 0

    def list_all(self):
        self.reads += 1
        return [{"id": "orders", "query_mode": "local"}]


class FakeJobs:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def enqueue(self, kind: str, payload: dict, *, priority: int = 0, idempotency_key: str | None = None) -> dict:
        row = {"id": f"job_{len(self.rows) + 1}", "kind": kind, "payload": payload, "status": "queued", "error": None}
        self.rows.append(row)
        return row

    def get(self, job_id: str):
        return next((r for r in self.rows if r["id"] == job_id), None)


@pytest.fixture
def stack(pg_engine_at_head, tmp_path, monkeypatch):
    """A real artifact with real queries, readable over the reader host."""
    from app.instance_config import artifacts_limits
    from src.artifacts.live_data import LiveDataService
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifact_data_pg import ArtifactDataPgRepository
    from src.repositories.design_systems_pg import DesignSystemsPgRepository
    from src.repositories.artifact_comments_pg import ArtifactCommentsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository
    from src.repositories.users_pg import UsersPgRepository

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    with pg_engine_at_head.begin() as conn:
        for uid, email in ((OWNER, "o@example.com"), (READER, "r@example.com"), (SERVICE, "svc@example.com")):
            conn.execute(
                sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
                {"id": uid, "e": email},
            )
        for gid in (SHARE_GROUP, "grp-everyone"):
            conn.execute(
                sa.text(
                    "INSERT INTO user_groups (id, name, created_at) VALUES (:id, :n, now()) ON CONFLICT DO NOTHING"
                ),
                {"id": gid, "n": gid},
            )

    config = {
        "enabled": True,
        "host": HOST,
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
    }
    repo = ArtifactsPgRepository(pg_engine_at_head)
    data_repo = ArtifactDataPgRepository(pg_engine_at_head)
    users = UsersPgRepository(pg_engine_at_head)
    store = FakeObjectStore()
    runner = FakeRunner()
    jobs = FakeJobs()
    limits = artifacts_limits()

    svc = ArtifactsService(
        repo=repo,
        comments_repo=ArtifactCommentsPgRepository(pg_engine_at_head),
        store=store,
        limits=limits,
        config=config,
        design_systems_repo=DesignSystemsPgRepository(pg_engine_at_head),
    )
    from src import repositories

    catalog = FakeCatalog()
    build = repositories._build
    monkeypatch.setattr(repositories, "_build", lambda key: catalog if key == "table_registry" else build(key))
    live = LiveDataService(
        repo=repo,
        data_repo=data_repo,
        store=store,
        runner=runner,
        cache=FakeCache(),
        limits=limits,
        users_repo=users,
        jobs_repo=jobs,
        # The reader may read every table the queries touch; revocation is
        # covered in tests/artifacts/test_live_data.py.
        table_access=lambda user, table_id: True,
    )

    artifact = svc.create(
        actor={"id": OWNER},
        title="Live",
        content={"html": "<p>hi</p>"},
        visibility="instance",
        instance_audience="everyone",
        comments_open=False,
        reader_menu=True,
        password=None,
        design_system_ref=None,
        queries=QUERIES,
    )
    # The backing account may serve the group this artifact is shared with —
    # and Everyone, because the artifact is instance-wide (the audience rule
    # counts that as sharing with the Everyone group).
    from src.artifacts.audience import everyone_group_id

    users.set_artifact_audience(SERVICE, [SHARE_GROUP, everyone_group_id()])
    repo.set_data_settings(artifact["id"], data_mode="shared", data_identity_user_id=SERVICE)

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.users_repo", lambda: users)
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: jobs, raising=False)
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: config)
    monkeypatch.setattr("app.auth.access._user_group_ids", lambda user_id: set())
    return {
        "repo": repo,
        "data_repo": data_repo,
        "service": svc,
        "live": live,
        "runner": runner,
        "jobs": jobs,
        "store": store,
        "catalog": catalog,
        "artifact": repo.get(artifact["id"]),
    }


@pytest.fixture
def client(shared_app, stack) -> TestClient:
    from app.api import artifacts_reader

    shared_app.dependency_overrides[artifacts_reader.live_data_dependency] = lambda: stack["live"]
    try:
        yield TestClient(shared_app, base_url=BASE_URL)
    finally:
        shared_app.dependency_overrides.pop(artifacts_reader.live_data_dependency, None)


def _auth(stack, user_id: str = READER, binding: dict | None = None) -> dict:
    """A data token as the reader page would mint it — bound to the HEAD
    version's query hash, which the routes now verify."""
    from app.artifacts.reader_auth import mint_data_token
    from src.repositories import artifacts_repo

    pub = artifacts_repo().get(stack["artifact"]["id"]) or stack["artifact"]
    head = artifacts_repo().get_version(pub["id"], int(pub["head_version"])) if pub.get("head_version") else None
    import time

    token = mint_data_token(
        pub,
        user_id=user_id,
        version_number=(head or {}).get("number"),
        queries_hash=(head or {}).get("queries_hash"),
        binding=binding or {"sb": "cookie", "sms": int(time.time() * 1000) - 1, "sadm": user_id, "rsid": "rs-test"},
    )
    return {"Authorization": f"Bearer {token}"}


# -- shared mode -----------------------------------------------------------


def test_a_shared_snapshot_is_stored_once_and_served_to_every_reader(client, stack):
    share = stack["artifact"]["share_id"]
    # Nothing has run yet: the manifest knows the query, the snapshot is empty.
    manifest = client.get(f"/p/{share}/data", headers=_auth(stack)).json()
    assert manifest["mode"] == "shared"
    assert [q["name"] for q in manifest["queries"]] == ["revenue"]
    assert client.get(f"/p/{share}/data/revenue", headers=_auth(stack)).status_code == 404

    # The worker's half of the refresh, run inline here.
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    assert {c["user"]["id"] for c in stack["runner"].calls} == {SERVICE}

    body = client.get(f"/p/{share}/data/revenue", headers=_auth(stack)).json()
    assert body["columns"] == ["n"] and body["rows"] == [[1]]
    assert body["generation"] == 1
    assert body["stale_seconds"] is not None


@pytest.mark.parametrize(
    "route",
    ["/p/{share}/data/revenue", "/api/artifacts/{id}/data/revenue", "/api/artifacts/{id}/data"],
)
def test_a_data_read_loads_the_registry_and_the_manifest_once(client, stack, monkeypatch, route):
    from app.auth.jwt import create_access_token

    artifact = stack["artifact"]
    stack["live"].refresh_shared(artifact, actor_user_id=READER)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: stack["live"])
    queries_key = stack["repo"].get_version(artifact["id"], int(artifact["head_version"]))["queries_key"]
    reads: list[str] = []
    real_get_bytes = stack["store"].get_bytes
    monkeypatch.setattr(stack["store"], "get_bytes", lambda key: reads.append(key) or real_get_bytes(key))
    if route.startswith("/p/"):
        headers = _auth(stack)
    else:
        client = TestClient(client.app)
        headers = {"Authorization": f"Bearer {create_access_token(OWNER, 'o@example.com')}"}
    stack["catalog"].reads = 0

    response = client.get(route.format(share=artifact["share_id"], id=artifact["id"]), headers=headers)

    assert response.status_code == 200, response.text
    assert stack["catalog"].reads == 1
    assert reads.count(queries_key) == 1


def test_a_data_read_without_rows_reads_no_snapshot_object_and_is_refused_alike(client, stack, monkeypatch):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    artifact = stack["artifact"]
    stack["live"].refresh_shared(artifact, actor_user_id=READER)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: stack["live"])
    object_key = stack["data_repo"].get(artifact["id"], "revenue")["object_key"]
    api = TestClient(client.app)
    headers = {"Authorization": f"Bearer {create_access_token(OWNER, 'o@example.com')}"}
    full = api.get(f"/api/artifacts/{artifact['id']}/data", headers=headers).json()
    reads: list[str] = []
    real_get_bytes = stack["store"].get_bytes
    monkeypatch.setattr(stack["store"], "get_bytes", lambda key: reads.append(key) or real_get_bytes(key))

    response = api.get(f"/api/artifacts/{artifact['id']}/data?rows=false", headers=headers)

    assert response.status_code == 200, response.text
    assert object_key not in reads
    body = response.json()
    rowless, snapshot = body["snapshots"]["revenue"], full["snapshots"]["revenue"]
    assert "rows" not in rowless and snapshot["rows"] == [[1]]
    for key in ("columns", "row_count", "refreshed_at", "generation", "last_error"):
        assert rowless[key] == snapshot[key]
    assert rowless["verification"]["status"] == snapshot["verification"]["status"]

    users_repo().set_artifact_audience(SERVICE, [SHARE_GROUP])
    for path in ("data", "data?rows=false"):
        refused = api.get(f"/api/artifacts/{artifact['id']}/{path}", headers=headers)
        assert refused.status_code == 409
        assert refused.json()["detail"]["error"] == "audience_exceeded"


def test_a_result_stored_truncated_is_refused_by_name_and_listed_as_a_query_error(client, stack, monkeypatch):
    from app.auth.jwt import create_access_token

    artifact = stack["artifact"]
    stack["live"].refresh_shared(artifact, actor_user_id=READER)
    with stack["data_repo"].engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_data_snapshots SET truncated = true WHERE artifact_id = :pid"),
            {"pid": artifact["id"]},
        )
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: stack["live"])

    reader = client.get(f"/p/{artifact['share_id']}/data/revenue", headers=_auth(stack))
    assert reader.status_code == 422, reader.text
    assert reader.json()["error"] == "row_cap_exceeded" and "[[1]]" not in reader.text
    manifest = client.get(f"/p/{artifact['share_id']}/data", headers=_auth(stack)).json()
    assert manifest["queries"][0]["error_code"] == "row_cap_exceeded"

    api = TestClient(client.app)
    headers = {"Authorization": f"Bearer {create_access_token(OWNER, 'o@example.com')}"}
    named = api.get(f"/api/artifacts/{artifact['id']}/data/revenue", headers=headers)
    assert named.status_code == 422 and named.json()["detail"]["error"] == "row_cap_exceeded"
    listing = api.get(f"/api/artifacts/{artifact['id']}/data", headers=headers)
    assert listing.status_code == 200
    snapshot = listing.json()["snapshots"]["revenue"]
    assert snapshot["rows"] == [] and snapshot["error_code"] == "row_cap_exceeded"
    assert "row limit" in snapshot["last_error"]


def test_a_stored_snapshot_the_manifest_does_not_name_is_a_404(client, stack):
    """A row for a query the head no longer publishes is not reachable with a
    valid token -- the route answers ``no_such_query``, not the old rows."""
    share = stack["artifact"]["share_id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    row = stack["data_repo"].get(stack["artifact"]["id"], "revenue")
    with stack["data_repo"].engine.begin() as conn:
        stack["data_repo"].upsert(
            conn,
            artifact_id=stack["artifact"]["id"],
            query_name="removed",
            generation=row["generation"],
            version_number=row["version_number"],
            queries_hash=row["queries_hash"],
            object_key=row["object_key"],
            row_count=1,
            bytes=1,
            columns=["n"],
            refreshed_by=SERVICE,
        )
    response = client.get(f"/p/{share}/data/removed", headers=_auth(stack))
    assert response.status_code == 404
    assert response.json()["error"] == "no_such_query"


def test_a_refresh_request_queues_exactly_one_job_and_the_status_is_readable(client, stack):
    share = stack["artifact"]["share_id"]
    first = client.post(f"/p/{share}/data/refresh", headers=_auth(stack))
    assert first.status_code == 202, first.text
    job_id = first.json()["job_id"]
    # Deduplicated on the artifact: a second reader pressing Refresh joins the
    # queued run rather than starting another one.
    second = client.post(f"/p/{share}/data/refresh", headers=_auth(stack))
    assert second.status_code == 202
    assert stack["jobs"].rows[0]["payload"]["artifact_id"] == stack["artifact"]["id"]

    status = client.get(f"/p/{share}/data/jobs/{job_id}", headers=_auth(stack)).json()
    assert status["status"] == "queued"


def test_the_cadence_answers_the_last_result_instead_of_re_running(client, stack):
    share = stack["artifact"]["share_id"]
    stack["live"].refresh_shared(stack["artifact"], actor_user_id=READER)
    response = client.post(f"/p/{share}/data/refresh", headers=_auth(stack))
    assert response.status_code == 200
    assert response.json()["refreshed"] is False
    assert response.json()["next_allowed_at"]


def test_an_anonymous_reader_gets_no_data(client, stack):
    """An instance artifact refuses an anonymous caller at the document (a
    browser would be redirected into the handoff; this machine caller gets
    401), and its data routes refuse outright — a redirect is not an answer a
    `fetch` can act on, so `sign_in_required` is said plainly."""
    share = stack["artifact"]["share_id"]
    assert client.get(f"/p/{share}", follow_redirects=False).status_code == 401
    response = client.get(f"/p/{share}/data")
    assert response.status_code == 403
    assert response.json()["error"] == "sign_in_required"


def test_sharing_beyond_the_backing_account_audience_cuts_the_data_off(client, stack):
    from src.repositories.users_pg import UsersPgRepository

    share = stack["artifact"]["share_id"]
    assert client.get(f"/p/{share}/data", headers=_auth(stack)).status_code == 200
    # The admin narrows the account to one group while the artifact stays
    # instance-wide: the sharing now exceeds the audience.
    UsersPgRepository(stack["data_repo"].engine).set_artifact_audience(SERVICE, [SHARE_GROUP])
    response = client.get(f"/p/{share}/data", headers=_auth(stack))
    assert response.status_code == 403
    assert response.json()["error"] == "audience_exceeded"


# -- viewer mode -----------------------------------------------------------


def test_a_viewer_refresh_runs_as_the_reader_and_is_never_stored(client, stack, monkeypatch):
    share = stack["artifact"]["share_id"]
    stack["repo"].set_data_settings(stack["artifact"]["id"], data_mode="viewer", data_identity_user_id=None)
    stack["artifact"] = stack["repo"].get(stack["artifact"]["id"])
    # The owner published the version and is an approved live-data author.
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: uid == OWNER)

    # Viewer data waits for the version's security review: requested lazily
    # on the first call, nothing runs meanwhile.
    held = client.post(f"/p/{share}/data/refresh", headers=_auth(stack))
    assert held.status_code == 409 and held.json()["error"] == "code_review_pending"
    assert stack["runner"].calls == []
    assert stack["repo"].get_version(stack["artifact"]["id"], 1)["code_review_state"] == "pending"
    assert [row["kind"] for row in stack["jobs"].rows] == ["artifacts-code-review"]
    manifest = client.get(f"/p/{share}/data", headers=_auth(stack)).json()
    assert manifest["held"]["error"] == "code_review_pending" and manifest["can_refresh"] is False

    from src.artifacts import code_review as cr

    cr.admin_decide(
        stack["artifact"], number=None, decision="approve", reason="checked by hand", admin_id=OWNER, repo=stack["repo"]
    )

    # Before any run, the viewer's own result does not exist yet.
    empty = client.get(f"/p/{share}/data/revenue", headers=_auth(stack))
    assert empty.status_code == 409 and empty.json()["error"] == "refresh_required"

    refreshed = client.post(f"/p/{share}/data/refresh", headers=_auth(stack))
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["snapshots"]["revenue"]["rows"] == [[1]]
    # As the reader, never as the owner or a service account.
    assert stack["runner"].calls[-1]["user"]["id"] == READER
    # Cached for that reader alone: nothing reached the object store or the
    # snapshot table, which every other reader would see.
    assert stack["data_repo"].list(stack["artifact"]["id"]) == []

    served = client.get(f"/p/{share}/data/revenue", headers=_auth(stack)).json()
    assert served["rows"] == [[1]]

    from app.auth.jwt import create_access_token
    from src.source_access.refusals import SourceAccessRefusal

    def refuse(*_args, **_kwargs):
        raise SourceAccessRefusal("credential_missing", connection="bigquery", user_id=OWNER)

    monkeypatch.setattr(stack["runner"], "run", refuse)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: stack["live"])
    api = TestClient(client.app).get(
        f"/api/artifacts/{stack['artifact']['id']}/data/revenue",
        headers={"Authorization": f"Bearer {create_access_token(OWNER, 'o@example.com')}"},
    )
    assert api.status_code == 200, api.text
    assert api.json()["error"] and "credential_missing" not in api.json()["error"]
    assert api.json()["error_connection"] == {"key": "bigquery", "label": "Google (BigQuery)"}


def test_a_viewer_version_by_an_unapproved_author_is_held_even_when_reviewed(client, stack, monkeypatch):
    share = stack["artifact"]["share_id"]
    stack["repo"].set_data_settings(stack["artifact"]["id"], data_mode="viewer", data_identity_user_id=None)
    stack["artifact"] = stack["repo"].get(stack["artifact"]["id"])
    from src.artifacts import code_review as cr

    cr.admin_decide(
        stack["artifact"], number=None, decision="approve", reason="checked by hand", admin_id=OWNER, repo=stack["repo"]
    )
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: False)
    response = client.post(f"/p/{share}/data/refresh", headers=_auth(stack))
    assert response.status_code == 409 and response.json()["error"] == "viewer_data_author_not_approved"
    assert stack["runner"].calls == []


def test_with_retention_off_an_earlier_day_result_asks_for_a_refresh(client, stack, monkeypatch):
    share = stack["artifact"]["share_id"]
    stack["repo"].set_data_settings(stack["artifact"]["id"], data_mode="viewer", data_identity_user_id=None)
    stack["artifact"] = stack["repo"].get(stack["artifact"]["id"])
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: uid == OWNER)
    from src.artifacts import code_review as cr

    cr.admin_decide(
        stack["artifact"], number=None, decision="approve", reason="checked by hand", admin_id=OWNER, repo=stack["repo"]
    )
    stack["live"].limits = {**stack["live"].limits, "viewer_result_retention_s": 0}
    assert client.post(f"/p/{share}/data/refresh", headers=_auth(stack)).status_code == 200
    assert client.get(f"/p/{share}/data/revenue", headers=_auth(stack)).json()["rows"] == [[1]]

    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    cache = stack["live"].cache
    for key, raw in list(cache.values.items()):
        if key.startswith("artdata:"):
            payload = json.loads(raw)
            for entry in payload["results"].values():
                entry["run_date"] = yesterday
            cache.values[key] = json.dumps(payload)

    response = client.get(f"/p/{share}/data/revenue", headers=_auth(stack))
    assert response.status_code == 409 and response.json()["error"] == "refresh_required"
    manifest = client.get(f"/p/{share}/data", headers=_auth(stack)).json()
    assert manifest["can_refresh"] is True
    assert {q["name"]: q["refreshed_at"] for q in manifest["queries"]}["revenue"] is None


def _age_viewer_entries(cache, seconds: int) -> None:
    for key, raw in list(cache.values.items()):
        if not key.startswith("artdata:"):
            continue
        payload = json.loads(raw)
        for entry in payload["results"].values():
            for field_name in ("refreshed_at", "last_attempt_at", "expires_at"):
                if entry.get(field_name):
                    stamp = datetime.fromisoformat(entry[field_name]) - timedelta(seconds=seconds)
                    entry[field_name] = stamp.isoformat()
        payload["refreshed_at"] = (
            datetime.fromisoformat(payload["refreshed_at"]) - timedelta(seconds=seconds)
        ).isoformat()
        cache.values[key] = json.dumps(payload)


def test_a_per_reader_result_past_its_time_bound_has_no_count_in_the_status_and_zero_in_the_manifest(
    client, stack, monkeypatch
):
    from app.api.artifact_viewer_state import _live
    from app.auth.jwt import create_access_token
    from src.artifacts import code_review as cr

    share = stack["artifact"]["share_id"]
    stack["repo"].set_data_settings(stack["artifact"]["id"], data_mode="viewer", data_identity_user_id=None)
    stack["artifact"] = stack["repo"].get(stack["artifact"]["id"])
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: uid == OWNER)
    cr.admin_decide(
        stack["artifact"], number=None, decision="approve", reason="checked by hand", admin_id=OWNER, repo=stack["repo"]
    )
    assert client.post(f"/p/{share}/data/refresh", headers=_auth(stack)).status_code == 200

    bound = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    rule = f"SELECT * FROM orders WHERE CURRENT_TIMESTAMP < TIMESTAMPTZ '{bound}'"
    tables = [{"id": "orders", "query_mode": "local", "access_policy_sql": rule}]
    monkeypatch.setattr(stack["catalog"], "list_all", lambda: tables)
    _age_viewer_entries(stack["live"].cache, 900)

    manifest = client.get(f"/p/{share}/data", headers=_auth(stack)).json()
    assert next(q for q in manifest["queries"] if q["name"] == "revenue")["row_count"] == 0

    client.app.dependency_overrides[_live] = lambda: stack["live"]
    try:
        status = TestClient(client.app).get(
            f"/api/artifacts/{stack['artifact']['id']}/live-data-status",
            headers={"Authorization": f"Bearer {create_access_token(READER, 'r@example.com')}"},
        )
    finally:
        client.app.dependency_overrides.pop(_live, None)
    assert status.status_code == 200, status.text
    body = status.json()
    revenue = next(q for q in body["queries"] if q["name"] == "revenue")
    assert (body["scope"], revenue["state"], revenue["row_count"]) == ("personal", "withheld", None)
    assert body["withheld"] == ["revenue"]


def test_an_expired_row_policy_result_next_to_a_kept_one_is_recomputed_not_refused(client, stack, monkeypatch):
    from app.auth.jwt import create_access_token

    tables = [{"id": "orders", "query_mode": "local"}, {"id": "regions", "query_mode": "local"}]
    monkeypatch.setattr(stack["catalog"], "list_all", lambda: tables)
    stack["live"]._policy_fingerprint = lambda table_id, viewer: "rev-1" if table_id == "regions" else None
    stack["repo"].set_data_settings(stack["artifact"]["id"], data_mode="viewer", data_identity_user_id=None)
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: uid == OWNER)
    _publish(
        stack,
        [
            {"name": "revenue", "sql": "SELECT 1 AS n FROM orders"},
            {"name": "regional", "sql": "SELECT 2 AS n FROM regions"},
        ],
    )
    stack["artifact"] = stack["repo"].get(stack["artifact"]["id"])
    _decide(stack, int(stack["artifact"]["head_version"]), "approve")
    share = stack["artifact"]["share_id"]
    assert client.post(f"/p/{share}/data/refresh", headers=_auth(stack)).status_code == 200

    _age_viewer_entries(stack["live"].cache, 3 * 3600)
    expired = client.get(f"/p/{share}/data/regional", headers=_auth(stack))
    assert expired.status_code == 409 and expired.json()["error"] == "refresh_required"
    kept = client.get(f"/p/{share}/data/revenue", headers=_auth(stack))
    assert kept.status_code == 200 and kept.json()["rows"] == [[1]] and kept.json()["due"] is True

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: stack["live"])
    runs_before = len(stack["runner"].calls)
    api = TestClient(client.app).get(
        f"/api/artifacts/{stack['artifact']['id']}/data/regional",
        headers={"Authorization": f"Bearer {create_access_token(READER, 'r@example.com')}"},
    )
    assert api.status_code == 200, api.text
    body = api.json()
    assert body["rows"] == [[1]] and not body.get("error") and body["due"] is False and body["as_of"]
    assert "SELECT 2 AS n FROM regions" in [c["sql"] for c in stack["runner"].calls[runs_before:]]
    assert client.get(f"/p/{share}/data/regional", headers=_auth(stack)).status_code == 200


EDITOR = "artdata-editor"
NEW_QUERIES = [{"name": "revenue", "sql": "SELECT 2 AS n FROM orders", "description": "money"}]


def _viewer_with_approved_v1(stack, monkeypatch, *, reader_version_on: bool = True) -> None:
    stack["repo"].set_data_settings(stack["artifact"]["id"], data_mode="viewer", data_identity_user_id=None)
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: uid in (OWNER, EDITOR))
    monkeypatch.setattr("src.artifacts.code_review.reader_version_enabled", lambda: reader_version_on)
    _decide(stack, 1, "approve")


def _decide(stack, number: int, decision: str) -> dict:
    from src.artifacts import code_review as cr

    pub = stack["repo"].get(stack["artifact"]["id"])
    return cr.admin_decide(pub, number=number, decision=decision, reason="checked", admin_id=OWNER, repo=stack["repo"])


def _publish(stack, queries: list[dict], *, author: str = OWNER) -> int:
    head = stack["repo"].get(stack["artifact"]["id"])["head_version"]
    version = stack["service"].submit_version(
        actor={"id": OWNER},
        artifact_id=stack["artifact"]["id"],
        content={"html": f"<p>{queries[0]['sql']}</p>"},
        note=None,
        base_version=head,
        title=None,
        design_system_ref=None,
        queries=queries,
    )
    with stack["data_repo"].engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET author_user_id = :a WHERE artifact_id = :id AND number = :n"),
            {"a": author, "id": stack["artifact"]["id"], "n": version["number"]},
        )
    return int(version["number"])


def _page_token(stack, number: int, user_id: str = READER) -> dict:
    import time

    from app.artifacts.reader_auth import mint_data_token
    from src.artifacts.code_review import reader_version

    pub = stack["repo"].get(stack["artifact"]["id"])
    data_version = stack["repo"].get_version(pub["id"], int(reader_version(pub)))
    token = mint_data_token(
        pub,
        user_id=user_id,
        version_number=number,
        queries_hash=data_version["queries_hash"],
        binding={"sb": "cookie", "sms": int(time.time() * 1000) - 1, "sadm": user_id, "rsid": "rs-test"},
    )
    return {"Authorization": f"Bearer {token}"}


def test_an_unapproved_current_version_never_runs_its_queries_for_anyone(client, stack, monkeypatch):
    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    _publish(stack, NEW_QUERIES, author="artdata-unapproved")

    reader = client.post(f"/p/{share}/data/refresh", headers=_page_token(stack, 1))
    assert reader.status_code == 200, reader.text
    for number, user in ((2, READER), (2, OWNER)):
        held = client.post(f"/p/{share}/data/refresh", headers=_page_token(stack, number, user))
        assert held.status_code == 409 and held.json()["error"] == "viewer_data_author_not_approved"
    assert [call["sql"] for call in stack["runner"].calls] == [QUERIES[0]["sql"]]


def test_removing_the_reader_versions_author_holds_at_once_without_falling_back(client, stack, monkeypatch):
    from src.artifacts import code_review as cr
    from src.artifacts.code_review import reader_version

    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    _publish(stack, NEW_QUERIES, author=EDITOR)
    _decide(stack, 2, "approve")
    _publish(stack, NEW_QUERIES)
    assert reader_version(stack["repo"].get(stack["artifact"]["id"])) == 2
    assert client.post(f"/p/{share}/data/refresh", headers=_page_token(stack, 2)).status_code == 200
    calls = len(stack["runner"].calls)

    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: uid == OWNER)
    readers_line = cr.status(stack["repo"].get(stack["artifact"]["id"]), repo=stack["repo"])["readers_message"]
    assert readers_line == cr.READERS_HELD.format(n=2)
    held = client.get(f"/p/{share}/data/revenue", headers=_page_token(stack, 2))
    assert held.status_code == 409 and held.json()["error"] == "viewer_data_author_not_approved"
    old_page = client.post(f"/p/{share}/data/refresh", headers=_page_token(stack, 1))
    assert old_page.status_code == 409 and old_page.json()["error"] == "viewer_data_author_not_approved"
    assert len(stack["runner"].calls) == calls


def test_a_token_is_refused_once_the_reader_versions_query_set_changes(client, stack, monkeypatch):
    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    _publish(stack, NEW_QUERIES)
    before = _page_token(stack, 1)
    assert client.get(f"/p/{share}/data", headers=before).status_code == 200

    _decide(stack, 2, "approve")
    refused = client.get(f"/p/{share}/data", headers=before)
    assert refused.status_code == 403 and refused.json()["error"] == "invalid_data_token"


def test_readers_stay_on_the_approved_version_while_the_current_one_is_held(client, stack, monkeypatch):
    from src.artifacts import code_review as cr

    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    _publish(stack, QUERIES)
    pub = stack["repo"].get(stack["artifact"]["id"])
    assert cr.as_seen_at(pub, "read")["head_version"] == 1
    assert cr.as_seen_at(pub, "manage")["head_version"] == 2
    token = _page_token(stack, 1)
    refreshed = client.post(f"/p/{share}/data/refresh", headers=token)
    assert refreshed.status_code == 200 and refreshed.json()["snapshots"]["revenue"]["rows"] == [[1]]
    status = cr.status(pub, repo=stack["repo"])
    assert status["reader_version"] == 1
    assert status["readers_message"] == "Readers see version 1 until this version passes the security check."

    _decide(stack, 2, "approve")
    assert client.get(f"/p/{share}/data/revenue", headers=token).status_code == 200
    assert cr.status(stack["repo"].get(pub["id"]), repo=stack["repo"])["readers_message"] is None
    assert _decide(stack, 1, "revoke")["readers_message"] is None
    _decide(stack, 1, "approve")
    revoked = _decide(stack, 2, "revoke")
    assert revoked["reader_version"] == 1 and revoked["readers_message"] == "Readers now see version 1."


def test_with_the_switch_off_readers_get_the_current_version_and_its_hold(client, stack, monkeypatch):
    from src.artifacts.code_review import reader_version

    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch, reader_version_on=False)
    _publish(stack, NEW_QUERIES)
    pub = stack["repo"].get(stack["artifact"]["id"])
    assert reader_version(pub) == 2
    held = client.post(f"/p/{share}/data/refresh", headers=_page_token(stack, 1))
    assert held.status_code == 409 and held.json()["error"] == "code_review_pending"
    assert stack["runner"].calls == []


def test_reader_calls_request_the_current_check_and_ignore_approvals_under_an_old_policy(client, stack, monkeypatch):
    from src.artifacts.code_review import reader_version

    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    _publish(stack, NEW_QUERIES, author="artdata-late")
    with stack["data_repo"].engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET code_review_state = NULL, code_review_run = NULL "
                "WHERE artifact_id = :id AND number = 2"
            ),
            {"id": stack["artifact"]["id"]},
        )
    assert client.post(f"/p/{share}/data/refresh", headers=_page_token(stack, 1)).status_code == 200
    assert stack["repo"].get_version(stack["artifact"]["id"], 2)["code_review_state"] is None

    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: True)
    assert client.get(f"/p/{share}/data", headers=_page_token(stack, 1)).status_code == 200
    assert stack["repo"].get_version(stack["artifact"]["id"], 2)["code_review_state"] == "pending"

    with stack["data_repo"].engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET code_review_policy = 'old' WHERE artifact_id = :id AND number = 1"),
            {"id": stack["artifact"]["id"]},
        )
    assert reader_version(stack["repo"].get(stack["artifact"]["id"])) == 2


def test_a_reader_gets_the_reader_versions_page_and_source_and_the_split_in_the_history(client, stack, monkeypatch):
    from app.artifacts.reader_auth import VIEWER_COOKIE
    from src.artifacts.secrets import mint_viewer_cookie

    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    _publish(stack, NEW_QUERIES)
    client.cookies.set(f"__Host-{VIEWER_COOKIE}", mint_viewer_cookie(READER, HOST), domain=HOST)

    page = client.get(f"/p/{share}")
    assert page.status_code == 200, page.text
    from app.artifacts.reader_auth import read_data_token

    token = re.search(r'data-token="([^"]+)"', page.text)
    assert token and read_data_token(token.group(1))["ver"] == 1
    source = client.get(f"/p/{share}/source")
    assert source.status_code == 200 and "SELECT 2" not in source.text
    history = client.get(f"/p/{share}/versions").json()
    assert (history["head_version"], history["reader_version"]) == (2, 1)


@pytest.fixture
def viewer_frames(monkeypatch):
    import app.switches

    real = app.switches.switch_value
    monkeypatch.setattr("app.switches.switch_value", lambda name: True if name == "artifact_viewer" else real(name))


def _view_frame(client, stack, number: int):
    import json
    import time
    import uuid

    from app.coordination.factory import coordination
    from src.artifacts.secrets import embed_code_key

    now = time.time()
    code = uuid.uuid4().hex
    ticket = {
        "artifact_id": stack["artifact"]["id"],
        "share_id": stack["artifact"]["share_id"],
        "number": number,
        "user_id": READER,
        "host": HOST,
        "read_only": True,
        "purpose": "view",
        "binding": {
            "origin": {"k": "session", "iat": int(now) - 5, "exp": int(now) + 3600},
            "issued_ms": int(now * 1000) - 1,
            "admin": READER,
        },
    }
    coordination().kv_set(embed_code_key(code), json.dumps(ticket), ttl_s=60)
    frame = client.get(
        f"/p/{stack['artifact']['share_id']}/v/{number}/embed?c={code}&view=1", headers={"Accept": "text/html"}
    )
    assert frame.status_code == 200, frame.text
    return frame


def _frame_auth(frame) -> dict | None:
    found = re.search(r'data-token="([^"]+)"', frame.text)
    return {"Authorization": f"Bearer {found.group(1)}"} if found else None


def _rows_reaching(client, share: str, frame) -> list:
    auth = _frame_auth(frame)
    if auth is None:
        return []
    rows: list = []
    refreshed = client.post(f"/p/{share}/data/refresh", headers=auth)
    if refreshed.status_code == 200:
        body = refreshed.json()
        rows += (body.get("results") or {}).get("revenue", {}).get("rows") or []
        rows += (body.get("snapshots") or {}).get("revenue", {}).get("rows") or []
    served = client.get(f"/p/{share}/data/revenue", headers=auth)
    if served.status_code == 200:
        rows += served.json()["rows"]
    return rows


@pytest.mark.parametrize("state", ["pending", "flagged"])
def test_a_view_frame_of_a_version_whose_check_has_not_passed_gets_no_rows(
    client, stack, monkeypatch, viewer_frames, state
):
    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    number = _publish(stack, NEW_QUERIES)
    if state == "flagged":
        with stack["data_repo"].engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_versions SET code_review_state = 'flagged' WHERE artifact_id = :id AND number = :n"
                ),
                {"id": stack["artifact"]["id"], "n": number},
            )

    assert _rows_reaching(client, share, _view_frame(client, stack, number)) == []
    assert stack["runner"].calls == []


def test_a_view_frame_of_an_older_approved_version_reads_the_readers_rows(client, stack, monkeypatch, viewer_frames):
    from src.artifacts.code_review import reader_version

    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    _publish(stack, NEW_QUERIES, author=EDITOR)
    _decide(stack, 2, "approve")
    assert reader_version(stack["repo"].get(stack["artifact"]["id"])) == 2

    assert _rows_reaching(client, share, _view_frame(client, stack, 1)) == [[1], [1]]
    assert [call["user"]["id"] for call in stack["runner"].calls] == [READER]


@pytest.mark.parametrize("revoke", ["approval", "author"])
def test_revoking_the_shown_versions_approval_or_author_stops_a_view_frame_already_open(
    client, stack, monkeypatch, viewer_frames, revoke
):
    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    auth = _frame_auth(_view_frame(client, stack, 1))
    assert auth is not None
    assert client.post(f"/p/{share}/data/refresh", headers=auth).status_code == 200
    calls = len(stack["runner"].calls)

    if revoke == "approval":
        _decide(stack, 1, "revoke")
    else:
        monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: False)

    assert client.post(f"/p/{share}/data/refresh", headers=auth).status_code in (403, 409)
    assert client.get(f"/p/{share}/data/revenue", headers=auth).status_code in (403, 409)
    assert len(stack["runner"].calls) == calls


def test_a_view_frame_token_stops_when_the_reader_versions_queries_change(client, stack, monkeypatch, viewer_frames):
    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    _publish(stack, NEW_QUERIES)
    auth = _frame_auth(_view_frame(client, stack, 1))
    assert auth is not None
    assert client.get(f"/p/{share}/data", headers=auth).status_code == 200

    _decide(stack, 2, "approve")
    refused = client.get(f"/p/{share}/data", headers=auth)
    assert refused.status_code == 403 and refused.json()["error"] == "invalid_data_token"
    assert client.post(f"/p/{share}/data/refresh", headers=auth).status_code == 403
    assert stack["runner"].calls == []


def test_a_view_frame_of_a_held_version_keeps_its_form_responses(client, stack, monkeypatch, viewer_frames):
    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    with stack["data_repo"].engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET form_responses = true WHERE id = :id"), {"id": stack["artifact"]["id"]}
        )
    number = _publish(stack, NEW_QUERIES)

    frame = _view_frame(client, stack, number)
    assert 'data-form-responses="1"' in frame.text
    assert _rows_reaching(client, share, frame) == []
    assert stack["runner"].calls == []


def test_markdown_download_gives_a_reader_the_version_readers_see(client, stack, monkeypatch):
    from app.auth.jwt import create_access_token

    _viewer_with_approved_v1(stack, monkeypatch)
    number = _publish(stack, NEW_QUERIES)
    api = TestClient(client.app)
    route = f"/api/artifacts/{stack['artifact']['id']}/markdown"
    reader = {"Authorization": f"Bearer {create_access_token(READER, 'r@example.com')}"}
    owner = {"Authorization": f"Bearer {create_access_token(OWNER, 'o@example.com')}"}

    held = api.get(route, headers=reader)
    assert held.status_code == 200, held.text
    assert "SELECT 2" not in held.text
    assert api.get(route, params={"version": number}, headers=reader).status_code == 404
    assert "SELECT 2" in api.get(route, headers=owner).text


class _Tokens:
    def __init__(self, surface: str) -> None:
        self.surface = surface
        self.reads_left: int | None = None

    def get_by_id(self, token_id: str):
        if self.reads_left is not None:
            if self.reads_left <= 0:
                raise RuntimeError("token row unreadable")
            self.reads_left -= 1
        return {
            "id": token_id,
            "user_id": READER,
            "revoked_at": None,
            "expires_at": None,
            "scopes": None,
            "surface": self.surface,
        }


@pytest.mark.parametrize("origin", ["session", "pat", "code", "cookie", "view_as"])
@pytest.mark.parametrize("surface", ["all", "stack", "unreadable"])
def test_an_admins_rows_follow_the_credential_that_opened_the_page(client, stack, monkeypatch, origin, surface):
    import time

    from app.auth.elevation import admin_reach

    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    monkeypatch.setattr("app.auth.access.is_user_admin", lambda user_id, conn=None: user_id == READER)
    stack["live"]._table_access = lambda user, table_id: admin_reach(user)
    tokens = _Tokens("stack" if surface == "stack" else "all")
    monkeypatch.setattr("src.repositories.access_token_repo", lambda: tokens)
    now_ms = int(time.time() * 1000) - 1
    pat = {"k": "pat", "jti": "tok-1"}
    cookie = {"sb": "cookie", "sms": now_ms, "sadm": READER, "rsid": "rs-test"}
    binding = {
        "session": cookie,
        "pat": {"sb": "pat", "pjti": "tok-1"},
        "code": {"sb": "code", "cms": now_ms, "cadm": READER, "org": pat},
        "cookie": {**cookie, "org": pat},
        "view_as": {**cookie, "sadm": OWNER},
    }[origin]

    renewed = client.post(f"/p/{share}/data/token", headers=_auth(stack, binding=binding))
    assert renewed.status_code == 200, renewed.text
    if surface == "unreadable":
        tokens.reads_left = 1
    refreshed = client.post(f"/p/{share}/data/refresh", headers={"Authorization": f"Bearer {renewed.json()['token']}"})
    assert refreshed.status_code == 200, refreshed.text
    full = origin == "session" or (origin != "view_as" and surface == "all")
    body = refreshed.json()
    shown = (body.get("snapshots") or {}).get("revenue") or body["results"]["revenue"]
    assert bool(shown.get("rows")) is full


def test_usage_rows_cached_at_full_reach_are_not_current_for_a_narrower_credential(stack, monkeypatch):
    from app.auth import view_as
    from src.source_access.principal import with_read_actor

    monkeypatch.setattr("app.auth.access.is_user_admin", lambda user_id, conn=None: True)
    monkeypatch.setattr("app.api.query.can_read_transcripts", lambda user_id, conn=None: False)
    monkeypatch.setattr("app.api.query.reads_transcript_derived", lambda user, conn=None: False)
    wide = stack["live"]._policy_revision("agnes_sessions", {"id": READER})
    narrow = stack["live"]._policy_revision("agnes_sessions", {"id": READER, "credential_surface": "stack"})
    viewed = stack["live"]._policy_revision(
        "agnes_sessions", with_read_actor({"id": READER}, actor_user_id=OWNER, via="test")
    )
    viewed_narrow = stack["live"]._policy_revision(
        "agnes_sessions",
        with_read_actor({"id": READER, "credential_surface": "stack"}, actor_user_id=None, via="reader_host_view_as"),
    )
    assert None not in (wide, narrow, viewed, viewed_narrow)
    assert len({wide, narrow, viewed, viewed_narrow}) == 4
    token = view_as.set_active_for_request(view_as.ViewAsTicket(OWNER, "o@example.com", OWNER, "o@example.com"))
    try:
        assert stack["live"]._policy_revision("agnes_sessions", {"id": READER}) == wide
    finally:
        view_as.reset_for_request(token)


def test_a_view_as_page_and_its_data_token_read_usage_tables_under_one_scope(stack):
    from starlette.requests import Request

    from app.artifacts import reader_auth
    from src.artifacts.secrets import mint_viewer_cookie
    from src.repositories import artifacts_repo

    pub = artifacts_repo().get(stack["artifact"]["id"])
    version = artifacts_repo().get_version(pub["id"], int(pub["head_version"]))

    def request(name: str, value: str) -> Request:
        return Request(
            {
                "type": "http",
                "method": "GET",
                "scheme": "https",
                "path": f"/p/{pub['share_id']}",
                "query_string": b"",
                "server": (HOST, 443),
                "headers": [(b"host", HOST.encode()), (name.encode(), value.encode())],
            }
        )

    cookie = mint_viewer_cookie(READER, HOST, view_as=True, viewer_user_id=OWNER)
    page = reader_auth.resolve_reader_context(
        request("cookie", f"__Host-{reader_auth.VIEWER_COOKIE}={cookie}"), pub["share_id"]
    )
    token = reader_auth.mint_data_token(
        pub,
        user_id=READER,
        queries_hash=version["queries_hash"],
        read_only=page.read_only,
        binding=page.binding,
    )
    data = reader_auth.verify_data_token(request("authorization", f"Bearer {token}"), pub["share_id"])
    revision = stack["live"]._policy_revision
    assert "view_as" in revision("agnes_sessions", page.user)
    assert revision("agnes_sessions", page.user) == revision("agnes_sessions", data.user)


def test_a_refused_viewer_filtered_result_stays_for_the_credential_that_ran_it(stack, monkeypatch):
    import json

    from src.artifacts.filtered_runs import FilteredRuns, _entry_key

    _viewer_with_approved_v1(stack, monkeypatch)
    pub = stack["repo"].get(stack["artifact"]["id"])
    live = stack["live"]
    entry = {
        "status": "ready",
        "kind": "params",
        "query": "revenue",
        "manifest_hash": live.manifest(pub).hash,
        "data_generation": int(pub.get("data_generation") or 0),
        "tables": ["orders"],
        "policies": {"orders": "another-scope"},
        "expires_at": "2999-01-01T00:00:00+00:00",
        "rows": [[1]],
    }
    live.cache.kv_set(_entry_key("run-1"), json.dumps(entry))
    refused = FilteredRuns(live)._body(pub, "run-1", entry, {"id": READER}, {"id": READER})
    assert refused["status"] == "failed" and "rows" not in refused
    assert "access policy" in refused["error"]
    assert live.cache.kv_get(_entry_key("run-1")) is not None


def _progressive(client, stack, monkeypatch, *, warm: bool = False) -> dict:
    import threading
    import time
    from types import SimpleNamespace

    from app.artifacts import viewer_refresh_runs as runs

    monkeypatch.setattr(runs, "_ACTIVE", {})
    monkeypatch.setattr(runs, "_RUNS", runs.OrderedDict())
    monkeypatch.setattr(runs, "_EXECUTING", {})
    now = [1000.0]
    monkeypatch.setattr(runs, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr("src.artifacts.live_data._viewer_query_concurrency", lambda: (1, 8))
    share = stack["artifact"]["share_id"]
    _viewer_with_approved_v1(stack, monkeypatch)
    queries = [{"name": f"q{n}", "sql": f"SELECT {n} AS n FROM orders"} for n in range(4)]
    number = _publish(stack, queries)
    _decide(stack, number, "approve")
    second = threading.Event()
    called: list[tuple[str, int]] = []
    blocks = {"at": 2}

    def run(sql: str, *, user: dict, max_rows: int, timeout_s: int, shared_identity: bool = False, http_request=None):
        called.append((next(q["name"] for q in queries if q["sql"].split(" AS")[0] in sql), threading.get_ident()))
        if len(called) == blocks["at"]:
            second.wait(10)
        return FakeResult(rows=[[len(called)]])

    monkeypatch.setattr(stack["runner"], "run", run)
    token = _page_token(stack, number)
    if warm:
        blocks["at"] = 6
        assert client.post(f"/p/{share}/data/refresh", headers=token).status_code == 200
        monkeypatch.setattr(stack["live"], "next_allowed_at", lambda artifact, viewer=None: None)
    first = len(called) + 1
    started = client.post(f"/p/{share}/data/refresh?progressive=1", headers=token)
    assert started.status_code == 202, started.text
    poll = f"/p/{share}/data/refresh/{started.json()['run_id']}"
    deadline = time.monotonic() + 10
    body = client.get(poll, headers=token).json()
    while body["completed"] != ["q0"] and time.monotonic() < deadline:
        body = client.get(poll, headers=token).json()
    assert body["status"] == "running" and body["snapshots"]["q0"]["rows"] == [[first]]
    assert client.get(f"/p/{share}/data/q0", headers=token).json()["rows"] == [[first]]
    now[0] += runs.LEASE_S + 1
    return {
        "runs": runs,
        "share": share,
        "token": token,
        "run_id": started.json()["run_id"],
        "poll": poll,
        "deadline": deadline,
        "second": second,
        "called": called,
    }


def _until_ended(client, world: dict, poll: str) -> dict:
    import time

    ended = client.get(f"{poll}?after=9", headers=world["token"]).json()
    while ended["status"] == "running" and time.monotonic() < world["deadline"]:
        ended = client.get(f"{poll}?after=9", headers=world["token"]).json()
    return ended


def test_a_progressive_refresh_publishes_each_entry_and_calls_nothing_once_its_reader_is_gone(
    client, stack, monkeypatch
):
    world = _progressive(client, stack, monkeypatch)
    share, token = world["share"], world["token"]
    world["second"].set()
    assert _until_ended(client, world, world["poll"])["status"] == "stopped"
    assert [name for name, _ in world["called"]] == ["q0", "q1"]
    assert client.get(f"/p/{share}/data/q1", headers=token).json()["rows"] == [[2]]
    assert client.get(f"/p/{share}/data/q0", headers=token).json()["rows"] == [[1]]
    skipped = client.get(f"/p/{share}/data/q2", headers=token)
    assert (skipped.status_code, skipped.json()["error"]) == (409, "refresh_required")


def test_a_stopped_refresh_of_a_warm_report_keeps_the_numbers_it_did_not_reach(client, stack, monkeypatch):
    world = _progressive(client, stack, monkeypatch, warm=True)
    share, token = world["share"], world["token"]
    world["second"].set()
    assert _until_ended(client, world, world["poll"])["status"] == "stopped"
    names = ("q0", "q1", "q2", "q3")
    rows = {name: client.get(f"/p/{share}/data/{name}", headers=token).json()["rows"] for name in names}
    assert rows == {"q0": [[5]], "q1": [[6]], "q2": [[3]], "q3": [[4]]}
    stamps = {q["name"]: q["refreshed_at"] for q in client.get(f"/p/{share}/data", headers=token).json()["queries"]}
    assert stamps["q2"] < stamps["q0"]


def test_a_reopened_report_runs_the_queries_an_abandoned_refresh_left_out(client, stack, monkeypatch):
    import time

    world = _progressive(client, stack, monkeypatch)
    runs, share, token = world["runs"], world["share"], world["token"]
    returned = client.post(f"/p/{share}/data/refresh?progressive=1", headers=token)
    assert returned.status_code == 202 and returned.json()["run_id"] != world["run_id"]
    assert set(runs._EXECUTING) == {world["run_id"], returned.json()["run_id"]}
    world["second"].set()
    assert _until_ended(client, world, world["poll"])["status"] == "stopped"
    replacement = f"/p/{share}/data/refresh/{returned.json()['run_id']}"
    assert _until_ended(client, world, replacement)["status"] == "done"
    while runs._EXECUTING and time.monotonic() < world["deadline"]:
        client.get(f"{replacement}?after=9", headers=token)
    assert runs._EXECUTING == {}
    first_thread = world["called"][0][1]
    assert [name for name, thread in world["called"] if thread == first_thread] == ["q0", "q1"]
    assert [name for name, thread in world["called"] if thread != first_thread] == ["q0", "q1", "q2", "q3"]
    assert client.get(f"/p/{share}/data/q3", headers=token).status_code == 200
