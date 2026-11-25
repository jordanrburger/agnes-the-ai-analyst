from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import sqlalchemy as sa

from connectors.sharepoint import graph_client
from connectors.sharepoint.access import memberships, walk
from connectors.sharepoint.access.enumerate import EnumerationInvalid
from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.content_delta import first_listing_cursor
from connectors.sharepoint.settings import SharePointSettings
from src.repositories import corpus_files_repo, sharepoint_acl_repo, sharepoint_memberships_repo
from tests.db_pg.test_graph_audience import (  # noqa: F401
    _seed_collection,
    _seed_corpus_file,
    _seed_uploader,
    pg_env,
)

TENANT = "11111111-1111-1111-1111-111111111111"
DRIVE = "b!drive"
SITE_URL = "https://contoso.sharepoint.com/sites/x"
SITE_ID = "contoso.sharepoint.com,site-guid,web-guid"
SETTINGS = SharePointSettings(tenant_id=TENANT, client_id="c", private_key="pem", credential_source="vault")
CONFIG = {"scopes": [{"source_scope_id": "folder-a", "drive_id": DRIVE, "collection_id": "col_a"}]}


def _perm(pid: str, grant: dict, *, roles=("read",), inherited: bool = False) -> dict:
    entry = {"id": pid, "roles": list(roles), "grantedToV2": grant}
    if inherited:
        entry["inheritedFrom"] = {}
    return entry


class FakeGraph:
    def __init__(self) -> None:
        self.root_shared = True
        self.page_size: int | None = None
        self.expire_next_link_once = False
        self.rows = [
            {"id": "root", "root": {}, "folder": {}, "shared": {}},
            {"id": "folder-a", "folder": {}, "parentReference": {"id": "root"}},
            {"id": "folder-b", "folder": {}, "parentReference": {"id": "root"}, "shared": {}},
            {"id": "item-plain", "file": {}, "parentReference": {"id": "folder-a"}},
            {"id": "item-unique", "file": {}, "parentReference": {"id": "folder-a"}, "shared": {}},
            {"id": "item-in-b", "file": {}, "parentReference": {"id": "folder-b"}},
            {"id": "item-shared-inherits", "file": {}, "parentReference": {"id": "folder-a"}, "shared": {}},
        ]
        self.permissions = {
            "root": [
                _perm("p-site", {"siteGroup": {"id": "5"}}, inherited=True),
                _perm("p-admin", {"user": {"id": "ADMIN-OID"}}, roles=("owner",), inherited=True),
            ],
            "folder-a": [_perm("p-site", {"siteGroup": {"id": "5"}}, inherited=True)],
            "folder-b": [_perm("p-g", {"group": {"id": "group-oid"}}), _perm("p-app", {"application": {"id": "a"}})],
            "item-unique": [
                _perm("p-direct", {"user": {"id": "direct-oid"}}),
                {
                    "id": "p-link",
                    "roles": ["read"],
                    "link": {"scope": "organization"},
                    "grantedToIdentitiesV2": [{"user": {"id": "redeemer-oid"}}],
                },
                _perm("p-restricted", {"user": {"id": "viewer-oid"}}, roles=("restrictedView",)),
            ],
            "item-shared-inherits": [_perm("p-site", {"siteGroup": {"id": "5"}}, inherited=True)],
        }
        self.users = {
            "full-oid": {"accountEnabled": True, "userType": "Member", "groups": ["group-oid"], "owned": []},
            "off-oid": {"accountEnabled": False, "userType": "Member", "groups": ["group-oid"], "owned": []},
        }
        self.site_groups = {"5": [{"PrincipalType": 1, "AadObjectId": {"NameId": "FULL-OID"}}], "9": None}
        self.changes: list[dict] = []
        self.list_items = {7: {"id": "folder-a", "parentReference": {"id": "root"}, "folder": {}}}

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlsplit(str(request.url))
        path, query = url.path, parse_qs(url.query)
        if request.method == "POST" and path.endswith("/$batch"):
            responses = []
            for sub in json.loads(request.content)["requests"]:
                item = sub["url"].split("/items/")[1].split("/")[0]
                if "/list/items/" in sub["url"]:
                    body = self.list_items.get(int(item))
                    responses.append({"id": sub["id"], "status": 200 if body else 404, "body": body or {}})
                    continue
                responses.append({"id": sub["id"], "status": 200, "body": {"value": self.permissions.get(item, [])}})
            return httpx.Response(200, json={"responses": responses})
        if path == f"/v1.0/drives/{DRIVE}":
            return httpx.Response(
                200, json={"sharePointIds": {"siteUrl": SITE_URL, "siteId": "site-guid", "webId": "web-guid"}}
            )
        if path.endswith("/root/delta"):
            if query.get("token") == ["latest"]:
                return httpx.Response(200, json={"value": [], "@odata.deltaLink": "https://graph/delta-link"})
            rows = [dict(r) for r in self.rows]
            if not self.root_shared:
                rows[0].pop("shared")
            if self.page_size is None:
                return httpx.Response(200, json={"value": rows})
            page = int(query.get("page", ["0"])[0])
            if page and self.expire_next_link_once:
                self.expire_next_link_once = False
                return httpx.Response(410, json={"error": {"code": "resyncRequired"}})
            chunk = rows[page * self.page_size : (page + 1) * self.page_size]
            body: dict = {"value": chunk}
            if (page + 1) * self.page_size < len(rows):
                body["@odata.nextLink"] = f"https://graph.microsoft.com/v1.0/drives/{DRIVE}/root/delta?page={page + 1}"
            return httpx.Response(200, json=body)
        if path == f"/v1.0/drives/{DRIVE}/list":
            return httpx.Response(200, json={"id": "list-guid"})
        if url.hostname == "contoso.sharepoint.com" and path.endswith("/_api/site/getchanges"):
            return httpx.Response(200, json={"d": {"results": self.changes}})
        if url.hostname == "contoso.sharepoint.com":
            if path.endswith("/roledefinitions"):
                return httpx.Response(200, json={"value": []})
            if path.endswith("/sitegroups"):
                return httpx.Response(200, json={"value": [{"Id": k, "Title": f"g{k}"} for k in self.site_groups]})
            group_id = path.split("sitegroups(")[1].split(")")[0]
            members = self.site_groups[group_id]
            return httpx.Response(403) if members is None else httpx.Response(200, json={"value": members})
        if path.startswith("/v1.0/users/"):
            oid = path.split("/")[3]
            if oid not in self.users:
                return httpx.Response(404, json={"error": {"code": "Request_ResourceNotFound"}})
            user = self.users[oid]
            if path.endswith("transitiveMemberOf/microsoft.graph.group"):
                return httpx.Response(200, json={"value": [{"id": g} for g in user["groups"]]})
            if path.endswith("ownedObjects/microsoft.graph.group"):
                return httpx.Response(200, json={"value": [{"id": g} for g in user["owned"]]})
            return httpx.Response(200, json={"id": oid, **user})
        return httpx.Response(404)


@pytest.fixture
def graph(pg_env, monkeypatch):  # noqa: F811
    _seed_uploader("uploader1")
    _seed_collection(collection_id="col_a", created_by="uploader1")
    fake = FakeGraph()
    files = {"f_plain": "item-plain", "f_unique": "item-unique", "f_b": "item-in-b", "f_inh": "item-shared-inherits"}
    for file_id, item in files.items():
        _seed_corpus_file(corpus_id="col_a", file_id=file_id, path=file_id)
        with pg_env.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_file_sources (corpus_file_id, corpus_id, source_stable_id) VALUES (:f, 'col_a', :s)"
                ),
                {"f": file_id, "s": f"graph:{item}"},
            )
            conn.execute(sa.text("UPDATE corpus_files SET sp_origin = 'sharepoint' WHERE id = :f"), {"f": file_id})

    async def token(*_a, **_k):
        return "tok"

    monkeypatch.setattr(graph_client, "get_app_token", token)
    for module in (walk, memberships):
        monkeypatch.setattr(module, "load_connection", lambda _cid: {"id": "conn1", "config": CONFIG})
        monkeypatch.setattr(module, "resolve_sharepoint_settings", lambda _c: SETTINGS)
        monkeypatch.setattr(
            module, "access_http", lambda s, **_: AccessHttp(s, transport=httpx.MockTransport(fake.handler))
        )
    return fake


def _rows(engine, sql: str) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text(sql))]


def _run_walk(connection_id: str, drive_id: str, *, budget_s: float | None = None, first_listing: bool = False) -> dict:
    while True:
        outcome = asyncio.run(
            walk.run_walk_slice(connection_id, drive_id, budget_s=budget_s, first_listing=first_listing)
        )
        if outcome.done:
            return outcome.summary


def test_walk_writes_sets_bindings_and_exclusions(graph, pg_env):  # noqa: F811
    summary = _run_walk("conn1", DRIVE)
    assert summary["roots"] == 3 and summary["candidates"] == 5
    assert _rows(
        pg_env,
        "SELECT c.root_item_id, p.root_item_id FROM sp_acl_sets c LEFT JOIN sp_acl_sets p ON p.id = c.parent_acl_set_id ORDER BY 1",
    ) == [
        ("folder-b", "root"),
        ("item-unique", "root"),
        ("root", None),
    ]
    assert _rows(
        pg_env,
        "SELECT b.corpus_file_id, s.root_item_id FROM sp_file_bindings b JOIN sp_acl_sets s ON s.id = b.acl_set_id ORDER BY 1",
    ) == [
        ("f_b", "folder-b"),
        ("f_inh", "root"),
        ("f_plain", "root"),
        ("f_unique", "item-unique"),
    ]
    assert _rows(
        pg_env,
        "SELECT s.root_item_id, p.principal_kind, p.principal_ref FROM sp_acl_set_principals p JOIN sp_acl_sets s ON s.id = p.acl_set_id ORDER BY 1, 3",
    ) == [
        ("folder-b", "entra_group", "group-oid"),
        ("item-unique", "entra_user", "direct-oid"),
        ("root", "entra_user", "admin-oid"),
        ("root", "sp_site_group", f"{SITE_ID}|5"),
    ]
    assert _rows(pg_env, "SELECT reason, entry_kind FROM sp_acl_entry_exclusions ORDER BY 1") == [
        ("redeemed_link", "link:organization"),
        ("unknown_role", "user"),
    ]
    assert _rows(pg_env, "SELECT delta_status, acl_cursor IS NOT NULL, site_id FROM sp_drives") == [
        ("ok", True, SITE_ID)
    ]


def test_a_first_listing_walk_that_resumes_a_leftover_checkpoint_still_prepares_the_content_stream(graph, pg_env):  # noqa: F811
    graph.page_size = 1
    assert not asyncio.run(walk.run_walk_slice("conn1", DRIVE, budget_s=0)).done
    _run_walk("conn1", DRIVE, first_listing=True)
    assert _rows(pg_env, "SELECT content_cursor, content_read_at IS NOT NULL FROM sp_drives") == [
        (first_listing_cursor(DRIVE), True)
    ]


@pytest.mark.parametrize(("first_listing", "content_jobs"), [(False, 0), (True, 1)])
def test_the_walk_job_prepares_the_first_listing_and_queues_the_content_delta_only_when_asked(
    graph,  # noqa: F811
    pg_env,  # noqa: F811
    first_listing,
    content_jobs,
):
    from app.coordination.factory import reset_coordination_for_tests
    from app.worker import kinds_sharepoint_access as kinds
    from app.worker.registry import Deferred
    from src.repositories import source_connections_repo

    source_connections_repo().create(id="conn1", name="sp", source_type="sharepoint", config=CONFIG)
    reset_coordination_for_tests()
    payload = {"connection_id": "conn1", "drive_id": DRIVE, **({"first_listing": True} if first_listing else {})}
    result = kinds.run_sp_acl_walk(payload)
    while isinstance(result, Deferred):
        result = kinds.run_sp_acl_walk(payload)
    assert result["status"] == "ok"
    assert _rows(pg_env, "SELECT content_cursor, content_read_at IS NOT NULL FROM sp_drives") == [
        (first_listing_cursor(DRIVE) if first_listing else "https://graph/delta-link", first_listing)
    ]
    assert _rows(pg_env, "SELECT count(*) FROM jobs WHERE kind = 'sp-content-delta'") == [(content_jobs,)]


def test_walk_without_shared_on_root_fails_and_keeps_earlier_data(graph, pg_env):  # noqa: F811
    _run_walk("conn1", DRIVE)
    graph.root_shared = False
    with pytest.raises(EnumerationInvalid):
        _run_walk("conn1", DRIVE)
    assert _rows(pg_env, "SELECT delta_status, walk_error IS NOT NULL FROM sp_drives") == [("ok", True)]
    assert _rows(pg_env, "SELECT count(*) FROM sp_acl_sets WHERE status = 'ok'") == [(3,)]


def test_second_walk_bumps_only_the_changed_set(graph, pg_env):  # noqa: F811
    _run_walk("conn1", DRIVE)
    graph.permissions["item-unique"] = graph.permissions["item-unique"][1:]
    graph.permissions["item-unique"].append(_perm("p-other", {"user": {"id": "other-oid"}}))
    _run_walk("conn1", DRIVE)
    assert _rows(pg_env, "SELECT root_item_id, version FROM sp_acl_sets ORDER BY 1") == [
        ("folder-b", 1),
        ("item-unique", 2),
        ("root", 1),
    ]


def _refresh_memberships(connection_id: str) -> tuple[dict[str, int], int]:
    parts = [{"kind": "site", "site_id": site} for site in sorted(memberships.connection_sites(connection_id))]
    parts.append({"kind": "users"})
    totals: dict[str, int] = {}
    runs = 0
    while parts:
        summary, follow = asyncio.run(memberships.refresh_part(connection_id, parts.pop(0)))
        runs += 1
        for key, value in summary.items():
            if isinstance(value, int):
                totals[key] = totals.get(key, 0) + value
        if follow is not None:
            parts.append(follow)
    return totals, runs


def test_membership_refresh_snapshots_users_and_site_groups(graph, pg_env):  # noqa: F811
    _run_walk("conn1", DRIVE)
    with pg_env.begin() as conn:
        for user_id, oid in (("u_full", "full-oid"), ("u_off", "off-oid")):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name) VALUES (:u, :e, :u)"), {"u": user_id, "e": f"{user_id}@x"}
            )
            conn.execute(
                sa.text(
                    "INSERT INTO user_external_identities (user_id, provider_type, subject, tenant_id, email_at_link) "
                    "VALUES (:u, :pt, :s, :t, :e)"
                ),
                {"u": user_id, "pt": memberships.entra_provider_type(), "s": oid, "t": TENANT, "e": f"{user_id}@x"},
            )
    summary, _runs = _refresh_memberships("conn1")
    assert summary["users_ok"] == 2 and summary["forbidden"] == 1
    repo = sharepoint_memberships_repo()
    full = repo.user_snapshot("u_full")
    assert {(p.kind, p.ref) for p in full["members"]} == {
        ("entra_user", "full-oid"),
        ("entra_group", "group-oid"),
        ("tenant_members", TENANT),
        ("tenant_all", TENANT),
    }
    off = repo.user_snapshot("u_off")
    assert off["account_enabled"] is False and off["members"] == []
    assert {(p.kind, p.ref) for p in repo.site_group_members("conn1", SITE_ID, "5")} == {("entra_user", "full-oid")}
    assert _rows(pg_env, "SELECT group_id, status FROM sp_site_group_snapshots ORDER BY 1") == [
        ("5", "ok"),
        ("9", "forbidden"),
    ]


def test_failed_membership_refresh_keeps_the_last_complete_snapshot(graph, pg_env):  # noqa: F811
    _run_walk("conn1", DRIVE)
    with pg_env.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u_full', 'u_full@x', 'u_full')"))
        conn.execute(
            sa.text(
                "INSERT INTO user_external_identities (user_id, provider_type, subject, tenant_id, email_at_link) "
                "VALUES ('u_full', :pt, 'full-oid', :t, 'u_full@x')"
            ),
            {"pt": memberships.entra_provider_type(), "t": TENANT},
        )
    _refresh_memberships("conn1")
    repo = sharepoint_memberships_repo()
    before = repo.user_snapshot("u_full")
    with pg_env.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE sp_membership_snapshots SET completed_at = completed_at - interval '1 day', last_attempt_at = last_attempt_at - interval '1 day'"
            )
        )
    original = graph.handler

    def failing(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("transitiveMemberOf/microsoft.graph.group"):
            return httpx.Response(403)
        return original(request)

    graph.handler = failing
    summary, _runs = _refresh_memberships("conn1")
    after = repo.user_snapshot("u_full")
    assert summary["users_failed"] == 1
    assert after["generation"] == before["generation"] and after["members"] == before["members"]
    assert after["last_attempt_status"] == "failed"


def test_unreachable_graph_records_the_failed_attempt_on_the_part(graph, pg_env, monkeypatch):  # noqa: F811
    _run_walk("conn1", DRIVE)
    with pg_env.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u_full', 'u_full@x', 'u_full')"))
        conn.execute(
            sa.text(
                "INSERT INTO user_external_identities (user_id, provider_type, subject, tenant_id, email_at_link) "
                "VALUES ('u_full', :pt, 'full-oid', :t, 'u_full@x')"
            ),
            {"pt": memberships.entra_provider_type(), "t": TENANT},
        )
    _refresh_memberships("conn1")
    repo = sharepoint_memberships_repo()
    before = repo.user_snapshot("u_full")
    with pg_env.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE sp_membership_snapshots SET completed_at = completed_at - interval '1 day', last_attempt_at = last_attempt_at - interval '1 day'"
            )
        )

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("All connection attempts failed", request=request)

    async def no_wait(_s: float) -> None:
        return None

    async def unreachable_token(*_a, **_k):
        raise httpx.ConnectError("All connection attempts failed")

    graph.handler = unreachable
    monkeypatch.setattr(
        memberships,
        "access_http",
        lambda s, **_: AccessHttp(s, transport=httpx.MockTransport(unreachable), sleep=no_wait),
    )
    with pytest.raises(graph_client.SharePointGraphError):
        asyncio.run(memberships.refresh_part("conn1", {"kind": "site", "site_id": SITE_ID}))
    monkeypatch.setattr(graph_client, "get_app_token", unreachable_token)
    with pytest.raises(httpx.ConnectError):
        asyncio.run(memberships.refresh_part("conn1", {"kind": "users"}))
    after = repo.user_snapshot("u_full")
    assert after["members"] == before["members"] and after["last_attempt_status"] == "failed"
    assert repo.site_group_status("conn1") == {"ok": 1, "forbidden": 1, "last_attempt_failed": 2}
    assert repo.snapshot_counts(TENANT, datetime.now(UTC))["last_attempt_failed"] == 1
    now = datetime.now(UTC)
    due = {"provider_type": memberships.entra_provider_type(), "pass_started_at": now + timedelta(seconds=1)}
    assert (
        repo.next_due_user(TENANT, now - timedelta(hours=1), retry_failed_before=now - timedelta(minutes=15), **due)
        is None
    )
    retried = repo.next_due_user(
        TENANT, now - timedelta(hours=1), retry_failed_before=now + timedelta(seconds=1), **due
    )
    assert retried is not None and retried["user_id"] == "u_full"


def _link(pg_env, user_id: str, oid: str) -> None:
    with pg_env.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, name) VALUES (:u, :e, :u)"), {"u": user_id, "e": f"{user_id}@x"}
        )
        conn.execute(
            sa.text(
                "INSERT INTO user_external_identities (user_id, provider_type, subject, tenant_id, email_at_link) "
                "VALUES (:u, :pt, :s, :t, :e)"
            ),
            {"u": user_id, "pt": memberships.entra_provider_type(), "s": oid, "t": TENANT, "e": f"{user_id}@x"},
        )


def test_a_deleted_entra_account_gets_an_empty_disabled_snapshot(graph, pg_env):  # noqa: F811
    _run_walk("conn1", DRIVE)
    _link(pg_env, "u_full", "full-oid")
    _refresh_memberships("conn1")
    del graph.users["full-oid"]
    sharepoint_memberships_repo().mark_due(TENANT, ["u_full"])
    summary, _runs = _refresh_memberships("conn1")
    after = sharepoint_memberships_repo().user_snapshot("u_full")
    assert summary["users_ok"] == 1
    assert after["account_enabled"] is False and after["members"] == [] and after["last_attempt_status"] == "ok"


def test_a_mark_that_lands_during_a_refresh_refreshes_the_person_again(graph, pg_env):  # noqa: F811
    _run_walk("conn1", DRIVE)
    _link(pg_env, "u_full", "full-oid")
    _refresh_memberships("conn1")
    repo = sharepoint_memberships_repo()
    original = graph.handler
    marks = []

    def mark_while_reading(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("transitiveMemberOf/microsoft.graph.group") and not marks:
            marks.append(repo.mark_due(TENANT, ["u_full"]))
            graph.users["full-oid"]["groups"] = []
        return original(request)

    graph.handler = mark_while_reading
    repo.mark_due(TENANT, ["u_full"])
    summary, _runs = _refresh_memberships("conn1")
    assert marks == [1] and summary["users_ok"] == 2
    assert ("entra_group", "group-oid") not in {(p.kind, p.ref) for p in repo.user_snapshot("u_full")["members"]}


def test_walk_logs_each_entry_of_a_hidden_membership_group(graph, pg_env, caplog):  # noqa: F811
    graph.permissions["folder-b"].append(_perm("p-hidden", {"siteGroup": {"id": "9"}}))
    _run_walk("conn1", DRIVE)
    _refresh_memberships("conn1")
    with caplog.at_level("INFO", logger="connectors.sharepoint.access.walk"):
        _run_walk("conn1", DRIVE)
    lines = [r.getMessage() for r in caplog.records if "hidden_membership" in r.getMessage()]
    assert len(lines) == 1
    assert "item=folder-b permission=p-hidden" in lines[0] and "principal=9" in lines[0]


def test_a_membership_part_past_its_deadline_continues_where_it_stopped(graph, pg_env, monkeypatch):  # noqa: F811
    from app.worker.kinds_sharepoint_access import membership_part_key

    _run_walk("conn1", DRIVE)
    for user_id, oid in (("u_full", "full-oid"), ("u_off", "off-oid")):
        _link(pg_env, user_id, oid)
    graph.users["third-oid"] = {"accountEnabled": True, "userType": "Member", "groups": [], "owned": []}
    _link(pg_env, "u_third", "third-oid")
    monkeypatch.setattr(memberships, "PART_DEADLINE_S", 0.0)
    keys: list[str] = []
    original = memberships.refresh_part

    async def keyed(connection_id: str, part: dict):
        keys.append(membership_part_key(connection_id, part))
        return await original(connection_id, part)

    monkeypatch.setattr(memberships, "refresh_part", keyed)
    summary, runs = _refresh_memberships("conn1")
    assert summary["groups"] == 2 and summary["users_ok"] == 3 and runs == 6
    assert len(set(keys)) == len(keys)
    assert _rows(pg_env, "SELECT group_id, status FROM sp_site_group_snapshots ORDER BY 1") == [
        ("5", "ok"),
        ("9", "forbidden"),
    ]


def test_a_walk_cut_into_one_page_slices_gives_the_same_result(graph, pg_env):  # noqa: F811
    whole = _run_walk("conn1", DRIVE)
    expected = _rows(pg_env, "SELECT root_item_id, version, principals_hash FROM sp_acl_sets ORDER BY 1")
    bindings = _rows(pg_env, "SELECT corpus_file_id, item_id FROM sp_file_bindings ORDER BY 1")
    graph.page_size = 2
    sliced = _run_walk("conn1", DRIVE, budget_s=0.0)
    assert sliced["slices"] > whole["slices"] and sliced["pages"] == 4
    assert _rows(pg_env, "SELECT root_item_id, version, principals_hash FROM sp_acl_sets ORDER BY 1") == expected
    assert _rows(pg_env, "SELECT corpus_file_id, item_id FROM sp_file_bindings ORDER BY 1") == bindings
    assert _rows(pg_env, "SELECT count(*) FROM sp_walk_items") == [(0,)]
    assert _rows(pg_env, "SELECT walk_checkpoint IS NULL FROM sp_drives") == [(True,)]


def test_an_expired_delta_link_restarts_the_enumeration_in_the_same_walk(graph, pg_env):  # noqa: F811
    graph.page_size = 3
    graph.expire_next_link_once = True
    summary = _run_walk("conn1", DRIVE, budget_s=0.0)
    assert summary["enumeration_restarts"] == 1 and summary["roots"] == 3
    assert _rows(pg_env, "SELECT delta_status FROM sp_drives") == [("ok",)]


def test_a_link_that_only_changes_scope_gets_a_new_version(graph, pg_env):  # noqa: F811
    _run_walk("conn1", DRIVE)
    counts = sharepoint_acl_repo().exclusion_counts("conn1")
    assert (counts["redeemed_link_items"], counts["redeemed_link_files"], counts["redeemed_link_redeemers"]) == (
        1,
        1,
        1,
    )
    link = next(e for e in graph.permissions["item-unique"] if e["id"] == "p-link")
    link["link"] = {"scope": "anonymous"}
    _run_walk("conn1", DRIVE)
    assert _rows(pg_env, "SELECT version FROM sp_acl_sets WHERE root_item_id = 'item-unique'") == [(2,)]
    assert _rows(pg_env, "SELECT entry_kind FROM sp_acl_entry_exclusions WHERE permission_id = 'p-link'") == [
        ("link:anonymous",)
    ]


def test_a_document_moved_to_another_collection_stays_bound(graph, pg_env):  # noqa: F811
    _seed_collection(collection_id="col_other", created_by="uploader1")
    assert corpus_files_repo().move_to_corpus("f_unique", "col_other")
    _run_walk("conn1", DRIVE)
    assert _rows(
        pg_env,
        "SELECT s.root_item_id, b.binding_state FROM sp_file_bindings b JOIN sp_acl_sets s ON s.id = b.acl_set_id "
        "WHERE b.corpus_file_id = 'f_unique'",
    ) == [("item-unique", "verified")]


def test_a_slice_whose_walk_slot_moves_away_is_cancelled(monkeypatch):
    from app.worker import kinds_sharepoint_access as kinds

    class Backend:
        def lease_renew(self, *_a, **_k) -> bool:
            return False

    cancelled = []

    async def slow_slice():
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    monkeypatch.setattr(kinds, "SLOT_HEARTBEAT_S", 0.01)
    with pytest.raises(kinds.SlotLost):
        asyncio.run(kinds._hold_slot_while(Backend(), "holder", slow_slice()))
    assert cancelled == [True]
