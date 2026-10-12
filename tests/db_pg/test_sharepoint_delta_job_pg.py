from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import sqlalchemy as sa

from connectors.sharepoint.access import delta_job
from connectors.sharepoint.access.http import AccessHttp
from src.repositories import sharepoint_drive_sync_repo
from tests.db_pg.test_graph_audience import pg_env  # noqa: F401
from tests.db_pg.test_sharepoint_walk_pg import (  # noqa: F401
    CONFIG,
    DRIVE,
    SETTINGS,
    _perm,
    _rows,
    graph,
    walk,
)

DELTA_BASE = f"https://graph.microsoft.com/v1.0/drives/{DRIVE}/root/delta"


@pytest.fixture
def feed(graph, pg_env, monkeypatch):  # noqa: F811
    walked = graph.handler
    state = {"rows": [], "gone": False}

    def handler(request: httpx.Request) -> httpx.Response:
        url = urlsplit(str(request.url))
        query = parse_qs(url.query)
        if url.path.endswith("/root/delta") and query.get("token") == ["latest"]:
            return httpx.Response(200, json={"value": [], "@odata.deltaLink": f"{DELTA_BASE}?token=fresh"})
        if url.path.endswith("/root/delta") and query.get("token") == ["walked"]:
            if state["gone"]:
                return httpx.Response(410, json={"error": {"code": "resyncRequired"}})
            return httpx.Response(200, json={"value": state["rows"], "@odata.deltaLink": f"{DELTA_BASE}?token=next"})
        return walked(request)

    graph.handler = handler
    monkeypatch.setattr(delta_job, "load_connection", lambda _cid: {"id": "conn1", "config": CONFIG})
    monkeypatch.setattr(delta_job, "resolve_sharepoint_settings", lambda _c: SETTINGS)
    monkeypatch.setattr(delta_job, "access_http", lambda s: AccessHttp(s, transport=httpx.MockTransport(graph.handler)))
    asyncio.run(walk.run_walk("conn1", DRIVE))
    with pg_env.begin() as conn:
        conn.execute(
            sa.text("UPDATE sp_drives SET acl_cursor = :c, delta_synced_at = now() - interval '1 hour'"),
            {"c": f"{DELTA_BASE}?token=walked"},
        )
    return state


def _request_round() -> None:
    assert sharepoint_drive_sync_repo().request_delta("conn1", DRIVE) is not None


def test_permission_change_bumps_the_set_and_renews_synced_at(graph, feed, pg_env):  # noqa: F811
    graph.permissions["item-unique"] = [_perm("p-other", {"user": {"id": "other-oid"}})]
    feed["rows"] = [{"id": "item-unique", "file": {}, "parentReference": {"id": "folder-a"}, "shared": {}}]
    _request_round()
    before = _rows(pg_env, "SELECT delta_synced_at FROM sp_drives")[0][0]
    summary = asyncio.run(delta_job.run_sp_delta("conn1", DRIVE))
    assert summary["changed_sets"] == 1 and "gone" not in summary
    assert _rows(pg_env, "SELECT root_item_id, version FROM sp_acl_sets ORDER BY 1") == [
        ("folder-b", 1),
        ("item-unique", 2),
        ("root", 1),
    ]
    after = _rows(pg_env, "SELECT delta_synced_at, completed_gen = requested_gen, acl_cursor FROM sp_drives")[0]
    assert after[0] > before and after[1] is True and after[2].endswith("token=next")


def test_gone_cursor_keeps_bindings_and_reports_the_gap(graph, feed, pg_env):  # noqa: F811
    feed["gone"] = True
    _request_round()
    before = _rows(pg_env, "SELECT delta_synced_at FROM sp_drives")[0][0]
    summary = asyncio.run(delta_job.run_sp_delta("conn1", DRIVE))
    assert summary["gone"] is True and summary["follow_ups"] == ["acl_refresh_all", "membership_refresh", "walk"]
    assert _rows(pg_env, "SELECT count(*) FROM sp_file_bindings WHERE binding_state = 'verified'") == [(4,)]
    row = _rows(pg_env, "SELECT delta_synced_at, acl_gap_since IS NOT NULL, acl_cursor FROM sp_drives")[0]
    assert row[0] == before and row[1] is True and row[2].endswith("token=fresh")
