from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
import sqlalchemy as sa

from tests.db_pg.test_knowledge_imports_pg import (  # noqa: F401
    SECRETS,
    _connect_oauth,
    _leak_blob,
    _row,
    _vault_key,
    env,
)

BASE = "/api/knowledge-imports"
TENANT = "/ex/confluence/cloud-1/wiki"
KIND = "knowledge-import-inventory"
BIG = 300 * 1024 * 1024

EXPECTED = {
    ("space", "1"),
    ("space", "2"),
    ("space", "3"),
    ("page", "100"),
    ("page", "101"),
    ("page", "102"),
    ("page", "103"),
    ("page", "200"),
    ("space_permission", "1:p1"),
    ("space_permission", "1:p2"),
    ("group", "g1"),
    ("folder", "500"),
    ("attachment", "a1"),
    ("attachment", "a2"),
}


def _page(pid, space, parent, status="current", number=1, parent_type="page"):
    return {
        "id": pid,
        "spaceId": space,
        "parentId": parent,
        "parentType": parent_type,
        "title": f"Page {pid}",
        "status": status,
        "authorId": "u1" if pid != "103" else "u2",
        "createdAt": "2024-01-01T00:00:00Z",
        "version": {"number": number, "createdAt": "2026-10-01T00:00:00Z"},
    }


class FakeConfluence:
    def __init__(self):
        self.calls: list[tuple[str, dict, dict]] = []
        self.hook = None
        self.expired: set[str] = set()
        self.page_size = 2
        self.restriction_limit = 200
        self.restriction_groups = [{"id": "gx", "name": "x"}, {"id": "gx", "name": "x"}]
        self.version_counts = {"a1": 3}

    def paged(self, path, query, items):
        offset = int(query["cursor"][1:]) if "cursor" in query else 0
        chunk = items[offset : offset + self.page_size]
        links = {}
        if offset + self.page_size < len(items):
            rest = {k: v for k, v in query.items() if k != "cursor"}
            links["next"] = f"/wiki{path}?{urlencode({**rest, 'cursor': f'c{offset + self.page_size}'})}"
        return {"results": chunk, "_links": links}

    def route(self, path, query):
        status = query.get("status")
        if path == "/api/v2/spaces":
            items = {
                "current": [
                    {"id": "1", "key": "ENG", "name": "Engineering", "type": "global", "status": "current"},
                    {"id": "2", "key": "~me", "name": "Personal", "type": "personal", "status": "current"},
                ],
                "archived": [{"id": "3", "key": "OLD", "name": "Old", "type": "global", "status": "archived"}],
            }[status]
            return self.paged(path, query, items)
        if path == "/api/v2/pages":
            items = {
                "current": [
                    _page("100", "1", "99"),
                    _page("101", "1", "100"),
                    _page("102", "1", "500", parent_type="folder"),
                    _page("103", "1", "500", parent_type="folder"),
                ],
                "archived": [_page("200", "3", None, "archived")],
            }[status]
            return self.paged(path, query, items)
        if path == "/api/v2/attachments":
            items = {
                "current": [
                    {
                        "id": "a1",
                        "title": "big.bin",
                        "pageId": "100",
                        "fileSize": BIG,
                        "status": "current",
                        "mediaType": "application/octet-stream",
                        "version": {"number": 3, "createdAt": "2026-09-01T00:00:00Z"},
                    },
                    {
                        "id": "a2",
                        "title": "small.txt",
                        "pageId": "101",
                        "fileSize": 10,
                        "status": "current",
                        "version": {"number": 1},
                    },
                ],
                "archived": [],
            }[status]
            return self.paged(path, query, items)
        if m := re.fullmatch(r"/api/v2/spaces/(\d+)/permissions", path):
            perms = {
                "1": [
                    {
                        "id": "p1",
                        "principal": {"type": "group", "id": "g1"},
                        "operation": {"key": "read", "targetType": "space"},
                    },
                    {
                        "id": "p2",
                        "principal": {"type": "user", "id": "u1"},
                        "operation": {"key": "read", "targetType": "space"},
                    },
                    {
                        "id": "p3",
                        "principal": {"type": "user", "id": "u1"},
                        "operation": {"key": "delete", "targetType": "page"},
                    },
                ]
            }
            return self.paged(path, query, perms.get(m.group(1), []))
        if path == "/rest/api/group/by-id":
            return {"type": "group", "id": query["id"], "name": "3rd-party vendors"}
        if path == "/api/v2/folders/500":
            return {
                "id": "500",
                "title": "Folder",
                "spaceId": "1",
                "status": "current",
                "parentId": "100",
                "parentType": "page",
            }
        if m := re.fullmatch(r"/api/v2/attachments/(a\d)/versions", path):
            return self.paged(path, query, [{"number": i} for i in range(self.version_counts.get(m.group(1), 1))])
        if m := re.fullmatch(r"/rest/api/content/(\d+)/restriction/byOperation/(read|update)", path):
            start = int(query.get("start", 0))
            limit = self.restriction_limit
            groups = self.restriction_groups if m.group(1) == "100" and m.group(2) == "read" else []
            return {
                "operation": m.group(2),
                "restrictions": {
                    "user": {"results": [], "limit": limit},
                    "group": {"results": groups[start : start + limit], "limit": limit},
                },
            }
        raise AssertionError(f"unexpected Confluence call {path}")

    def __call__(self, url, headers, client=None):
        parts = urlsplit(url)
        assert parts.netloc == "api.atlassian.com" and parts.path.startswith(TENANT + "/"), url
        path = parts.path[len(TENANT) :]
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append((path, query, dict(headers)))
        assert headers["Authorization"].startswith("Bearer AT")
        if self.hook is not None:
            short = self.hook(len(self.calls), path, query)
            if short is not None:
                return short[0], {k.lower(): v for k, v in short[1].items()}, b"{}"
        if query.get("cursor") in self.expired:
            return 410, {}, b"{}"
        return 200, {}, json.dumps(self.route(path, query)).encode()

    def count(self, path, **match):
        return len([1 for p, q, _ in self.calls if p == path and all(q.get(k) == v for k, v in match.items())])


@pytest.fixture
def inv(request, monkeypatch):
    ctx = request.getfixturevalue("env")
    from src.knowledge_import import atlassian, confluence_client

    ctx.world.scope = " ".join(atlassian.SCOPES)
    fake = FakeConfluence()
    sleeps: list[float] = []
    monkeypatch.setattr(confluence_client, "_send", fake)
    clock = [0.0]

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(
        confluence_client, "time", SimpleNamespace(sleep=sleep, monotonic=lambda: clock[0], time=lambda: clock[0])
    )
    ctx.fake, ctx.sleeps, ctx.mp = fake, sleeps, monkeypatch
    return ctx


def _connected(ctx) -> str:
    return str(_connect_oauth(ctx)["id"])


def _start(ctx, import_id):
    return ctx.client.post(f"{BASE}/{import_id}/inventory", headers=ctx.admin)


def _run(ctx):
    from app.worker.registry import ClaimContext, Deferred
    from src.knowledge_import.inventory import run_inventory
    from src.repositories import jobs_repo

    jobs = jobs_repo()
    job = jobs.claim_next(kinds=[KIND], worker_id="test-worker", lease_seconds=600)
    assert job is not None
    result = run_inventory(job["payload_json"], ClaimContext(job["id"], job["lease_token"]))
    if isinstance(result, Deferred):
        jobs.defer(job["id"], job["lease_token"], datetime.now(UTC) - timedelta(seconds=1), payload=result.payload)
    else:
        jobs.complete(job["id"], "test-worker", job["lease_token"], result=result)
    return result


def _run_to_end(ctx, limit=300):
    from app.worker.registry import Deferred

    for _ in range(limit):
        result = _run(ctx)
        if not isinstance(result, Deferred):
            return result
    raise AssertionError("the inventory never finished")


def _items(ctx, import_id=None) -> list[tuple[str, str]]:
    with ctx.engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT kind, source_id FROM knowledge_import_items ORDER BY kind, source_id"))
        return [tuple(r) for r in rows]


def _progress(ctx) -> dict:
    return _row(ctx)["progress"]


def _full_run(ctx) -> str:
    import_id = _connected(ctx)
    assert _start(ctx, import_id).status_code == 200
    assert _run_to_end(ctx)["state"] == "inventory_done"
    return import_id


def test_inventory_reads_the_site_and_builds_a_report_visible_to_the_account(inv, caplog):
    inv.cfg[("knowledge_import", "review_group_patterns")] = ["3RD"]
    import_id = _connected(inv)
    started = _start(inv, import_id)
    assert started.status_code == 200 and started.json()["state"] == "inventory_queued"
    assert _run_to_end(inv)["state"] == "inventory_done"

    row = _row(inv)
    assert row["state"] == "inventory_done" and row["error"] is None
    assert sorted(set(_items(inv))) == sorted(EXPECTED) and len(_items(inv)) == len(EXPECTED)
    report = row["report"]
    assert report["visibility"] == "visible_to_connected_account" and report["complete"] is True
    assert {k: v for k, v in report["totals"].items() if k in ("spaces", "pages", "folders", "whiteboards")} == {
        "spaces": 3,
        "pages": 5,
        "folders": 1,
        "whiteboards": 0,
    }
    totals = report["totals"]
    assert totals["attachments"] == 2 and totals["attachment_bytes"] == BIG + 10
    assert totals["older_attachment_versions"] == 2
    assert inv.fake.count("/api/v2/folders/500") == 1
    assert not [p for p, _, _ in inv.fake.calls if "comments" in p or "direct-children" in p]
    assert report["partly_covered"] == {"containers": "only_with_pages_under_them"}
    assert report["files"]["over_limit_count"] == 1 and report["depth"]["max"] == 3
    assert report["authors"]["distinct"] == 2
    spaces = {s["id"]: s for s in report["spaces"]}
    assert spaces["1"]["pages"] == 4 and spaces["1"]["attachments"] == 2
    assert spaces["1"]["read_access"]["users"] == 1 and spaces["1"]["read_access"]["groups"] == 1
    assert spaces["3"]["archived_pages"] == 1 and spaces["3"]["status"] == "archived"
    assert [g["name"] for g in report["review_groups"]] == ["3rd-party vendors"]
    assert {k: v["state"] for k, v in report["stages"].items() if v["state"] != "done"} == {"containers": "partial"}
    assert report["partly_covered"] == {"containers": "only_with_pages_under_them"}
    assert report["requests"]["count"] == len(inv.fake.calls)

    assert [q.get("cursor") for p, q, _ in inv.fake.calls if p == "/api/v2/pages" and q["status"] == "current"] == [
        None,
        "c2",
    ]
    assert inv.fake.count("/api/v2/spaces/2/permissions") == 0
    assert inv.fake.count("/api/v2/spaces", status="archived") == 1
    assert {h["Authorization"] for _, _, h in inv.fake.calls} == {"Bearer AT1"}

    one = inv.client.get(f"{BASE}/{import_id}", headers=inv.admin).json()
    assert one["progress"]["counts"]["page"] == 5 and "cursor" not in one["progress"]
    served = inv.client.get(f"{BASE}/{import_id}/report", headers=inv.admin)
    assert served.status_code == 200 and served.json()["report"]["totals"]["pages"] == 5
    with inv.engine.connect() as conn:
        actions = [r[0] for r in conn.execute(sa.text("SELECT action FROM audit_log"))]
        jobs = conn.execute(sa.text("SELECT error, CAST(payload_json AS TEXT) FROM jobs")).fetchall()
    assert "knowledge_import.inventory_finish" in actions
    blob = _leak_blob(inv, started, served) + str(jobs) + caplog.text
    assert not [s for s in SECRETS if s in blob] and "cursor=" not in blob


def test_a_restart_resumes_from_the_checkpoint_without_duplicate_or_skipped_pages(inv):
    from src.knowledge_import import inventory

    inv.mp.setattr(inventory, "SLICE_SECONDS", 0.0)
    import_id = _connected(inv)
    assert _start(inv, import_id).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    assert sorted(_items(inv)) == sorted(EXPECTED)
    cursors = [q.get("cursor") for p, q, _ in inv.fake.calls if p == "/api/v2/pages" and q["status"] == "current"]
    assert cursors == [None, "c2"]
    assert inv.fake.count("/api/v2/attachments/a1/versions") == 2
    assert inv.fake.count("/api/v2/spaces", status="current") == 1


def test_a_lost_claim_writes_nothing(inv):
    def steal(index, path, query):
        if index == 1:
            with inv.engine.begin() as conn:
                conn.execute(sa.text("UPDATE jobs SET lease_token = 'stolen' WHERE kind = :k"), {"k": KIND})

    inv.fake.hook = steal
    import_id = _connected(inv)
    assert _start(inv, import_id).status_code == 200
    from app.worker.registry import ClaimContext
    from src.knowledge_import.inventory import run_inventory
    from src.repositories import jobs_repo

    job = jobs_repo().claim_next(kinds=[KIND], worker_id="test-worker", lease_seconds=600)
    result = run_inventory(job["payload_json"], ClaimContext(job["id"], job["lease_token"]))
    assert result == {"abandoned": "lost"}
    assert _items(inv) == [] and len(inv.fake.calls) == 1
    assert _row(inv)["progress"] is None and _row(inv)["state"] == "inventory_running"


def test_closing_during_a_run_stops_it_and_stores_nothing_further(inv):
    import_id = _connected(inv)

    def close(index, path, query):
        if index == 3:
            assert inv.client.post(f"{BASE}/{import_id}/close", headers=inv.admin).status_code == 200

    inv.fake.hook = close
    assert _start(inv, import_id).status_code == 200
    assert _run_to_end(inv) == {"abandoned": "lost"}
    row = _row(inv)
    assert row["state"] == "closed" and row["access_token_enc"] is None and row["refresh_token_enc"] is None
    assert len(inv.fake.calls) == 3
    assert [k for k, _ in _items(inv)] == ["space", "space", "space"]


def test_cancel_stops_cooperatively_and_a_later_start_resumes_the_checkpoint(inv):
    import_id = _connected(inv)

    def cancel(index, path, query):
        if index == 3:
            assert inv.client.post(f"{BASE}/{import_id}/cancel", headers=inv.admin).status_code == 200

    inv.fake.hook = cancel
    assert _start(inv, import_id).status_code == 200
    result = _run_to_end(inv)
    assert result["state"] == "inventory_failed" and result["error"] == "cancelled"
    row = _row(inv)
    assert row["cancel_requested_at"] is None and row["report"]["complete"] is False
    assert "cancelled" in row["report"]["incomplete_reasons"] and len(inv.fake.calls) == 3

    inv.fake.hook = None
    assert _start(inv, import_id).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    assert sorted(_items(inv)) == sorted(EXPECTED)
    assert inv.fake.count("/api/v2/spaces", status="current") == 1


def test_an_expired_cursor_restarts_that_stage(inv):
    import_id = _connected(inv)
    stale = "/api/v2/pages?status=current&limit=250&sort=id&cursor=c99"
    progress = {
        "v": 1,
        "done": ["spaces_current", "spaces_archived", "space_permissions", "groups"],
        "not_covered": {},
        "forbidden": {},
        "stage": "pages_current",
        "cursor": stale,
    }
    with inv.engine.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_imports SET progress = CAST(:p AS jsonb)"), {"p": json.dumps(progress)})
    inv.fake.expired = {"c99"}
    assert _start(inv, import_id).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    assert _progress(inv)["restarts"] == 1
    assert [k for k, _ in _items(inv) if k == "page"] == ["page"] * 5
    assert inv.fake.count("/api/v2/pages", status="current") == 3
    assert inv.fake.count("/api/v2/spaces") == 0


def test_a_forbidden_space_is_recorded_and_the_run_finishes_incomplete(inv):
    inv.fake.hook = lambda index, path, query: (403, {}) if path == "/api/v2/spaces/1/permissions" else None
    assert _start(inv, _connected(inv)).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    row = _row(inv)
    assert row["progress"]["forbidden"] == {"space_permissions": 1}
    report = row["report"]
    assert report["complete"] is False and "forbidden_objects" in report["incomplete_reasons"]
    assert {s["id"]: s["permissions_denied"] for s in report["spaces"]}["1"] is True
    assert report["totals"]["pages"] == 5 and report["stages"]["attachment_versions"]["state"] == "done"


def test_a_missing_scope_marks_the_stage_not_covered_and_asks_nothing(inv):
    from src.knowledge_import import atlassian

    inv.world.scope = " ".join(s for s in atlassian.SCOPES if s != "read:group:confluence")
    assert _start(inv, _connected(inv)).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    row = _row(inv)
    assert row["progress"]["not_covered"] == {"groups": "insufficient_scope"}
    assert row["report"]["stages"]["groups"]["state"] == "not_covered"
    assert row["report"]["complete"] is False and "stage_not_covered" in row["report"]["incomplete_reasons"]
    assert not [p for p, _, _ in inv.fake.calls if "/group/" in p]


def test_a_long_retry_after_defers_in_full_and_server_errors_fail_keeping_the_checkpoint(inv):
    inv.fake.hook = lambda i, path, q: (
        (429, {"Retry-After": "3600"}) if path == "/api/v2/pages" and q["status"] == "current" else None
    )
    assert _start(inv, _connected(inv)).status_code == 200
    started = datetime.now(UTC)
    deferred = _run(inv)
    wait = (deferred.run_after - started).total_seconds()
    assert 3500 < wait <= 3700 and inv.sleeps == []
    assert _row(inv)["state"] == "inventory_running" and _progress(inv)["wait_until"] is not None

    inv.fake.hook = lambda i, path, q: (503, {}) if path == "/api/v2/attachments" else None
    result = _run_to_end(inv)
    assert result["state"] == "inventory_failed" and result["error"] == "upstream_error"
    assert inv.sleeps[:4] == [1.0, 2.0, 4.0, 8.0] and len(inv.sleeps) == 40
    row = _row(inv)
    assert row["progress"]["outages"] == 10
    assert row["progress"]["stage"] == "attachments_current" and "pages_archived" in row["progress"]["done"]

    inv.fake.hook = None
    assert _start(inv, str(row["id"])).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    assert sorted(_items(inv)) == sorted(EXPECTED)


def test_an_outage_defers_the_job_and_the_run_finishes_when_the_network_returns(inv):
    from app.worker.registry import Deferred

    inv.fake.hook = lambda i, path, q: (503, {}) if path == "/api/v2/attachments" else None
    assert _start(inv, _connected(inv)).status_code == 200
    first = _run(inv)
    assert isinstance(first, Deferred)
    progress = _progress(inv)
    assert progress["outages"] == 1 and progress["wait_until"] is not None
    assert _row(inv)["state"] == "inventory_running"
    inv.fake.hook = None
    assert _run_to_end(inv)["state"] == "inventory_done"
    assert _progress(inv)["outages"] == 0 and sorted(_items(inv)) == sorted(EXPECTED)


def test_invalid_grant_needs_a_reconnect_that_resumes_for_the_same_account_only(inv):
    from src.knowledge_import import inventory
    from src.repositories import knowledge_imports_repo

    import_id = _connected(inv)
    inv.mp.setattr(inventory, "SLICE_SECONDS", 0.0)
    assert _start(inv, import_id).status_code == 200
    assert _run(inv) is not None
    before = _items(inv)
    assert before
    with inv.engine.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_imports SET token_expires_at = now() - interval '1 minute'"))
    inv.world.refresh = "invalid_grant"
    assert _run(inv) == {"state": "needs_reconnect"}
    assert _row(inv)["state"] == "needs_reconnect"
    assert not [s for s in SECRETS if s in _leak_blob(inv)]

    assert _connected(inv) == import_id
    assert _items(inv) == before and _row(inv)["progress"] is not None
    inv.mp.setattr(inventory, "SLICE_SECONDS", 240.0)
    assert _start(inv, import_id).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    assert sorted(_items(inv)) == sorted(EXPECTED) and inv.fake.count("/api/v2/spaces", status="current") == 1

    row = _row(inv)
    other = knowledge_imports_repo().store_connection(
        import_id=import_id,
        expected_generation=row["generation"],
        user_id="admin1",
        auth_kind="oauth",
        cloud_id=row["cloud_id"],
        site_url=row["site_url"],
        account_id="acc-other",
        connected_account=None,
        scopes=row["scopes"],
        access_token="AT-other",
        refresh_token=None,
        expires_at=None,
    )
    assert other is not None and _items(inv) == []
    assert _row(inv)["progress"] is None and _row(inv)["report"] is None


def test_the_item_limit_stops_the_inventory_and_flags_it_incomplete(inv):
    inv.cfg[("knowledge_import", "max_items")] = 3
    assert _start(inv, _connected(inv)).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    row = _row(inv)
    assert len(_items(inv)) == 3 and row["progress"]["capped"] is True
    assert row["report"]["complete"] is False and "item_cap" in row["report"]["incomplete_reasons"]


def test_switching_the_feature_off_stops_a_run_and_close_still_works(inv):
    from src.knowledge_import import inventory

    inv.mp.setattr(inventory, "SWITCH_RECHECK_SECONDS", 0.0)
    import_id = _connected(inv)

    def off(index, path, query):
        if index == 2:
            inv.flags["confluence_import"] = False

    inv.fake.hook = off
    assert _start(inv, import_id).status_code == 200
    result = _run_to_end(inv)
    assert result["state"] == "inventory_failed" and result["error"] == "disabled"
    assert len(inv.fake.calls) == 2
    assert inv.client.get(f"{BASE}/{import_id}/report", headers=inv.admin).status_code == 404
    assert _start(inv, import_id).status_code == 404
    assert inv.client.post(f"{BASE}/{import_id}/close", headers=inv.admin).status_code == 200


def test_start_enqueues_atomically_and_refuses_a_second_start_or_an_idle_cancel(inv):
    import_id = _connected(inv)
    idle = inv.client.post(f"{BASE}/{import_id}/cancel", headers=inv.admin)
    assert idle.status_code == 409 and idle.json()["detail"]["error"] == "not_running"
    assert _start(inv, import_id).status_code == 200
    second = _start(inv, import_id)
    assert second.status_code == 409 and second.json()["detail"]["error"] == "inventory_running"
    generation = _row(inv)["generation"]
    with inv.engine.connect() as conn:
        jobs = conn.execute(
            sa.text("SELECT idempotency_key, payload_json FROM jobs WHERE kind = :k"), {"k": KIND}
        ).fetchall()
    assert len(jobs) == 1 and jobs[0][0] == f"{KIND}:{import_id}:{generation}"
    assert json.loads(jobs[0][1]) == {"import_id": import_id, "generation": generation}
    assert _row(inv)["state"] == "inventory_queued"


def test_a_closed_import_is_purged_with_its_items_after_the_retention_period(inv):
    from src.knowledge_import import service

    import_id = _full_run(inv)
    assert inv.client.post(f"{BASE}/{import_id}/close", headers=inv.admin).status_code == 200
    assert len(_items(inv)) == len(EXPECTED)
    assert service.run_sweep()["purged"] == 0
    with inv.engine.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_imports SET closed_at = now() - interval '100 days'"))
    assert service.run_sweep()["purged"] == 1
    assert _items(inv) == [] and _row(inv) == {}


def _claimed(ctx, import_id):
    from src.repositories import jobs_repo, knowledge_imports_repo

    assert _start(ctx, import_id).status_code == 200
    job = jobs_repo().claim_next(kinds=[KIND], worker_id="test-worker", lease_seconds=600)
    row = knowledge_imports_repo().begin_run(import_id, _row(ctx)["generation"], job["id"], job["lease_token"])
    assert row is not None
    return job


def test_a_token_refresh_outside_the_claim_changes_nothing(inv):
    from src.knowledge_import import service
    from src.repositories.knowledge_imports_pg import RunLost

    import_id = _connected(inv)
    job = _claimed(inv, import_id)
    generation = _row(inv)["generation"]
    expire = sa.text("UPDATE knowledge_imports SET token_expires_at = now() - interval '1 minute'")
    with inv.engine.begin() as conn:
        conn.execute(expire)
    before = _row(inv)["token_generation"]
    with pytest.raises(RunLost):
        service.ensure_access_token(import_id, generation, fence=(job["id"], "stolen"))
    assert _row(inv)["token_generation"] == before
    inv.world.refresh = "invalid_grant"
    with pytest.raises(RunLost):
        service.ensure_access_token(import_id, generation, fence=(job["id"], "stolen"))
    row = _row(inv)
    assert row["state"] == "inventory_running" and row["access_token_enc"] is not None
    inv.world.refresh = "ok"
    assert service.ensure_access_token(import_id, generation, fence=(job["id"], job["lease_token"])) == "AT2"


def test_lists_longer_than_ten_pages_are_read_to_the_end(inv):
    inv.fake.version_counts["a1"] = 25
    assert _start(inv, _connected(inv)).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    report = _row(inv)["report"]
    assert report["totals"]["older_attachment_versions"] == 24 and report["complete"] is True
    assert inv.fake.count("/api/v2/attachments/a1/versions") == 13
    assert report["truncated"] == {}


def test_the_limit_is_stored_with_the_batch_that_hit_it(inv):
    from src.repositories import knowledge_imports_repo

    import_id = _connected(inv)
    job = _claimed(inv, import_id)
    items = [{"kind": "page", "source_id": str(n)} for n in range(5)]
    result = knowledge_imports_repo().write_batch(
        import_id,
        _row(inv)["generation"],
        job["id"],
        job["lease_token"],
        items=items,
        patches=[],
        progress={"v": 1, "done": []},
        report=None,
        max_items=2,
    )
    assert result["capped"] is True
    assert len(_items(inv)) == 2 and _progress(inv)["capped"] is True


def test_read_restrictions_pages_users_and_groups_and_asks_only_for_the_read_operation(inv):
    from src.knowledge_import.confluence_client import ConfluenceClient
    from src.knowledge_import.inventory import read_restrictions

    inv.fake.restriction_limit = 2
    inv.fake.restriction_groups = [{"id": f"g{n}", "name": f"g{n}"} for n in range(5)]
    client = ConfluenceClient(base=f"https://api.atlassian.com{TENANT}", authorization=lambda: "Bearer AT1")
    result = read_restrictions(client, ["100", "101"])
    assert result["100"] == {"users": 0, "groups": 5, "truncated": False}
    assert result["101"]["groups"] == 0
    assert inv.fake.count("/rest/api/content/100/restriction/byOperation/update") == 0


def test_an_expired_nested_cursor_restarts_that_list_and_keeps_the_count_exact(inv):
    inv.fake.version_counts["a1"] = 5
    seen = {"failed": False}

    def expire_once(index, path, query):
        if path == "/api/v2/attachments/a1/versions" and query.get("cursor") == "c2" and not seen["failed"]:
            seen["failed"] = True
            return (410, {})

    inv.fake.hook = expire_once
    assert _start(inv, _connected(inv)).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    report = _row(inv)["report"]
    assert report["totals"]["older_attachment_versions"] == 4 and report["complete"] is True
    assert inv.fake.count("/api/v2/attachments/a1/versions") == 5


def test_a_nested_list_that_keeps_expiring_marks_the_inventory_incomplete_and_the_parent_unprocessed(inv):
    inv.fake.version_counts["a1"] = 5
    inv.fake.hook = lambda i, path, q: (
        (410, {}) if path == "/api/v2/attachments/a1/versions" and q.get("cursor") else None
    )
    assert _start(inv, _connected(inv)).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    row = _row(inv)
    assert row["progress"]["truncated"] == {"attachment_versions": 1}
    assert "truncated" in row["report"]["incomplete_reasons"] and row["report"]["complete"] is False
    with inv.engine.connect() as conn:
        flagged = dict(
            conn.execute(
                sa.text(
                    "SELECT source_id, payload ->> 'd_versions' FROM knowledge_import_items WHERE kind = 'attachment'"
                )
            ).fetchall()
        )
    assert flagged["a1"] is None


def test_a_persisted_limit_finalises_the_run_before_any_stage(inv):
    import_id = _connected(inv)
    with inv.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE knowledge_imports SET progress = CAST(:p AS jsonb)"),
            {"p": json.dumps({"v": 1, "done": [], "not_covered": {}, "forbidden": {}, "capped": True})},
        )
    assert _start(inv, import_id).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    assert inv.fake.calls == []
    report = _row(inv)["report"]
    assert report["complete"] is False and "item_cap" in report["incomplete_reasons"]


def test_a_run_started_by_the_earlier_version_finishes_without_its_removed_stage(inv):
    import_id = _connected(inv)
    old = {
        "v": 1,
        "done": [
            "spaces_current",
            "spaces_archived",
            "space_permissions",
            "groups",
            "pages_current",
            "pages_archived",
            "containers",
            "attachments_current",
            "attachments_archived",
            "comments",
        ],
        "not_covered": {},
        "forbidden": {"comments": 2},
        "truncated": {"comments": 1},
        "stage": "restrictions",
        "after": "100",
    }
    with inv.engine.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_imports SET progress = CAST(:p AS jsonb)"), {"p": json.dumps(old)})
    assert _start(inv, import_id).status_code == 200
    assert _run_to_end(inv)["state"] == "inventory_done"
    report = _row(inv)["report"]
    assert report["complete"] is True and report["forbidden"] == {} and report["truncated"] == {}
    assert (
        "comments" not in report["stages"]
        and "restrictions" not in report["stages"]
        and not [p for p, _, _ in inv.fake.calls if "comments" in p]
    )
