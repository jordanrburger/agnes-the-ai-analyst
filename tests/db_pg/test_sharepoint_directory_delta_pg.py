from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import sqlalchemy as sa

from connectors.sharepoint import graph_client
from connectors.sharepoint.access import directory_delta
from connectors.sharepoint.access.http import AccessHttp
from src.models.sharepoint_access import PrincipalKind
from src.repositories import sharepoint_directory_sync_repo, sharepoint_memberships_repo
from src.sharepoint_access.store_types import Principal
from tests.db_pg.test_graph_audience import pg_env  # noqa: F401
from tests.db_pg.test_sharepoint_walk_pg import SETTINGS, TENANT, _link

GRAPH = "https://graph.microsoft.com/v1.0"


class DirectoryGraph:
    def __init__(self) -> None:
        self.pages: dict[tuple[str, str], tuple[int, dict]] = {}
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlsplit(str(request.url))
        query = parse_qs(url.query)
        resource = url.path.rsplit("/", 2)[-2]
        self.requests.append(f"{resource}:{query.get('$deltatoken', ['?'])[0]}")
        status, body = self.pages.get((resource, query.get("$deltatoken", [""])[0]), (404, {}))
        return httpx.Response(status, json=body)

    def page(self, resource: str, token: str, rows: list[dict], *, next: str | None = None, delta: str | None = None):
        link = {"@odata.nextLink": next} if next else {"@odata.deltaLink": delta or f"{token}-next"}
        self.pages[(resource, token)] = (
            200,
            {"value": rows, **{k: f"{GRAPH}/{resource}/delta?$deltatoken={v}" for k, v in link.items()}},
        )


@pytest.fixture
def graph(pg_env, monkeypatch):  # noqa: F811
    fake = DirectoryGraph()

    async def token(*_a, **_k):
        return "tok"

    monkeypatch.setattr(graph_client, "get_app_token", token)
    monkeypatch.setattr(directory_delta, "load_connection", lambda _cid: {"id": "conn1", "config": {}})
    monkeypatch.setattr(directory_delta, "resolve_sharepoint_settings", lambda _c: SETTINGS)
    monkeypatch.setattr(
        directory_delta, "access_http", lambda s: AccessHttp(s, transport=httpx.MockTransport(fake.handler))
    )
    _link(pg_env, "u_one", "oid-one")
    _link(pg_env, "u_two", "oid-two")
    repo = sharepoint_memberships_repo()
    for user_id, oid, groups in (("u_one", "oid-one", ["g-keep"]), ("u_two", "oid-two", ["g-deleted"])):
        repo.replace_user_snapshot(
            user_id,
            tenant_id=TENANT,
            object_id=oid,
            account_enabled=True,
            user_type="Member",
            members={Principal(PrincipalKind.ENTRA_GROUP.value, g) for g in groups},
        )
    return fake


def _requested(pg_env) -> dict[str, datetime | None]:  # noqa: F811
    with pg_env.connect() as conn:
        rows = conn.execute(sa.text("SELECT user_id, refresh_requested_at FROM sp_membership_snapshots")).all()
    return {r[0]: r[1] for r in rows}


def _clear_requests(pg_env) -> None:  # noqa: F811
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE sp_membership_snapshots SET refresh_requested_at = NULL"))


def _run() -> dict:
    sharepoint_directory_sync_repo().request_reads("conn1", datetime.now(UTC))
    return asyncio.run(directory_delta.run_directory_delta("conn1"))


def test_first_read_restarts_from_latest_then_marks_only_changed_users_after_the_replication_delay(graph, pg_env):  # noqa: F811
    graph.page("groups", "latest", [], delta="g1")
    graph.page("users", "latest", [], delta="u1")
    summary = _run()
    assert summary["restarted"] == ["groups", "users"]
    assert all(t is not None and t > datetime.now(UTC) + timedelta(seconds=20) for t in _requested(pg_env).values())

    _clear_requests(pg_env)
    graph.page(
        "groups",
        "g1",
        [{"id": "g-keep", "members@delta": [{"@odata.type": "#microsoft.graph.user", "id": "OID-ONE"}]}],
        next="g2",
    )
    graph.page("groups", "g2", [{"id": "g-deleted", "@removed": {"reason": "changed"}}])
    graph.page("users", "u1", [{"id": "oid-stranger", "accountEnabled": False}])
    before = datetime.now(UTC)
    summary = _run()
    requested = _requested(pg_env)
    assert summary["marked"] == 2 and not summary["restarted"]
    assert all(t is not None and t >= before + timedelta(seconds=25) for t in requested.values())
    rows = sharepoint_directory_sync_repo().rows("conn1")
    assert rows["groups"]["delta_link"].endswith("g2-next") and rows["groups"]["next_link"] is None
    assert all(r["completed_gen"] == r["requested_gen"] and r["last_ok_at"] for r in rows.values())
    with pg_env.connect() as conn:
        delayed = conn.execute(
            sa.text("SELECT count(*) FROM jobs WHERE idempotency_key LIKE 'sp-membership-part:conn1:users-delayed:%'")
        ).scalar_one()
    assert delayed >= 1


def test_stale_next_link_falls_back_and_missing_consent_turns_tracking_off(graph, pg_env):  # noqa: F811
    repo = sharepoint_directory_sync_repo()
    repo.request_reads("conn1", datetime.now(UTC))
    with pg_env.begin() as conn:
        conn.execute(
            sa.text("UPDATE sp_directory_sync SET delta_link = :d, next_link = :n WHERE resource = 'groups'"),
            {"d": f"{GRAPH}/groups/delta?$deltatoken=good", "n": f"{GRAPH}/groups/delta?$deltatoken=stale"},
        )
        conn.execute(
            sa.text("UPDATE sp_directory_sync SET delta_link = :u WHERE resource = 'users'"),
            {"u": f"{GRAPH}/users/delta?$deltatoken=u1"},
        )
    graph.pages[("groups", "stale")] = (410, {"error": {"code": "resyncRequired"}})
    graph.page("groups", "good", [])
    graph.pages[("users", "u1")] = (403, {"error": {"code": "Authorization_RequestDenied"}})
    _clear_requests(pg_env)
    summary = _run()
    assert summary["consent_denied"] == ["users"] and not summary["restarted"]
    assert graph.requests[:2] == ["groups:stale", "groups:good"]
    assert set(_requested(pg_env).values()) == {None}
    from src.sharepoint_access.membership_tracking import connection_state

    rows = repo.rows("conn1")
    assert rows["groups"]["delta_link"].endswith("good-next")
    assert connection_state(rows, datetime.now(UTC)) == "off"
    assert repo.request_reads("conn1", datetime.now(UTC)) == ["groups"]


def test_a_marked_user_whose_refresh_failed_is_retried_in_the_document_read_model(graph, pg_env):  # noqa: F811
    from connectors.sharepoint.access.memberships import entra_provider_type

    repo = sharepoint_memberships_repo()
    now = datetime.now(UTC)
    repo.start_user_attempt("u_one", tenant_id=TENANT, object_id="oid-one")
    repo.record_user_attempt_failed("u_one", tenant_id=TENANT, object_id="oid-one", error="HTTP 503")
    with pg_env.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE sp_membership_snapshots SET completed_at = now() - interval '1 hour', "
                "refresh_requested_at = now() - interval '3 minutes', "
                "attempt_started_at = now() - interval '2 minutes', last_attempt_at = now() - interval '2 minutes' "
                "WHERE user_id = 'u_one'"
            )
        )
    due = {
        "provider_type": entra_provider_type(),
        "retry_failed_before": now - timedelta(minutes=10),
        "pass_started_at": now,
    }
    assert repo.next_due_user(TENANT, now - timedelta(hours=4), **due) is None
    retried = repo.next_due_user(
        TENANT, now - timedelta(hours=4), retry_requested_before=now - timedelta(minutes=1), **due
    )
    assert retried is not None and retried["user_id"] == "u_one"
    pending = repo.next_request_due_at(
        TENANT, provider_type=entra_provider_type(), retry_requested_before=now - timedelta(minutes=1)
    )
    assert pending is not None


def test_a_delta_link_outside_the_directory_feed_is_refused_and_not_stored(graph, pg_env):  # noqa: F811
    graph.page("groups", "latest", [], delta="g1")
    graph.page("users", "latest", [], delta="u1")
    _run()
    graph.pages[("groups", "g1")] = (
        200,
        {"value": [], "@odata.nextLink": f"{GRAPH}/users/oid-one/messages?$deltatoken=g2"},
    )
    graph.page("oid-one", "g2", [])
    graph.page("users", "u1", [])
    with pytest.raises(graph_client.SharePointGraphError):
        _run()
    rows = sharepoint_directory_sync_repo().rows("conn1")
    assert rows["groups"]["delta_link"].endswith("g1") and rows["groups"]["next_link"] is None
    assert "oid-one:g2" not in graph.requests


def _document_model(tmp_path, monkeypatch) -> None:
    import yaml

    import app.instance_config as ic

    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    (state / "instance.yaml").write_text(yaml.safe_dump({"sharepoint": {"read_model": "document"}}))
    ic.reset_cache()


def _queued(pg_env, kind: str) -> int:  # noqa: F811
    with pg_env.connect() as conn:
        return int(
            conn.execute(
                sa.text("SELECT count(*) FROM jobs WHERE kind = :k AND status = 'queued'"), {"k": kind}
            ).scalar_one()
        )


def test_an_unfinished_read_turns_delayed_and_marks_everyone_due_only_once(graph, pg_env):  # noqa: F811
    from src.repositories import source_connections_repo
    from src.sharepoint_access import membership_tracking

    source_connections_repo().create(id="conn1", name="Site", source_type="sharepoint", config={"tenant_id": TENANT})
    now = datetime.now(UTC)
    repo = sharepoint_directory_sync_repo()
    repo.request_reads("conn1", now - timedelta(minutes=6))
    _clear_requests(pg_env)

    membership_tracking.tick(["conn1"], now)
    assert membership_tracking.connection_state(repo.rows("conn1"), now) == "delayed"
    assert all(t is not None and t <= datetime.now(UTC) for t in _requested(pg_env).values())
    assert _queued(pg_env, "sp-directory-delta") == 1

    _clear_requests(pg_env)
    membership_tracking.tick(["conn1"], now + timedelta(minutes=5))
    assert set(_requested(pg_env).values()) == {None}

    graph.page("groups", "latest", [], delta="g1")
    graph.page("users", "latest", [], delta="u1")
    asyncio.run(directory_delta.run_directory_delta("conn1"))
    assert membership_tracking.connection_state(repo.rows("conn1"), datetime.now(UTC)) == "live"


def test_a_passing_consent_check_ends_the_backoff_only_in_the_document_read_model(graph, pg_env, tmp_path, monkeypatch):  # noqa: F811
    from src.sharepoint_access import membership_tracking

    repo = sharepoint_directory_sync_repo()
    now = datetime.now(UTC)
    repo.request_reads("conn1", now)
    repo.record_failure("conn1", "groups", "HTTP 403", consent_denied_until=now + timedelta(hours=1))
    repo.commit_round("conn1", "users", 1)

    assert membership_tracking.consent_confirmed("conn1", ["groups", "users"], now) == []
    assert membership_tracking.connection_state(repo.rows("conn1"), now) == "off"

    _document_model(tmp_path, monkeypatch)
    assert membership_tracking.consent_confirmed("conn1", ["groups", "users"], now) == ["groups"]
    rows = repo.rows("conn1")
    assert membership_tracking.connection_state(rows, now) == "live"
    assert rows["groups"]["requested_gen"] > rows["groups"]["completed_gen"]
    assert _queued(pg_env, "sp-directory-delta") == 1
