from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import sqlalchemy as sa

from connectors.sharepoint.access import acl_refresh, jobs
from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.access.reconcile import plan_dispatch, run_dispatch
from connectors.sharepoint.graph_batch import BatchStats
from src.repositories import sharepoint_acl_repo, sharepoint_state_repo, source_connections_repo
from src.sharepoint_access.settings import access_settings
from src.sharepoint_access.store_types import AclSetRead
from tests.db_pg.test_graph_audience import pg_env  # noqa: F401
from tests.db_pg.test_sharepoint_walk_pg import CONFIG, DRIVE, SETTINGS, _run_walk, graph, walk  # noqa: F401

NOW = datetime(2026, 10, 12, 12, 0, tzinfo=UTC)


def _row(**over):
    row = {
        "connection_id": "c1",
        "drive_id": "d1",
        "requested_gen": 3,
        "completed_gen": 3,
        "content_completed_gen": 3,
        "acl_read_at": NOW - timedelta(minutes=1),
        "content_read_at": NOW - timedelta(minutes=1),
        "content_managed": True,
        "acl_gap_since": None,
        "reconciled_at": NOW - timedelta(hours=1),
        "walk_running": False,
        "walk_finished_at": NOW - timedelta(hours=2),
    }
    return {**row, **over}


def _kinds(intents):
    return [(i.kind, i.drive_id) for i in intents]


def test_plan_idle_drive_only_keeps_the_membership_chain():
    assert _kinds(plan_dispatch([_row()], NOW, access_settings())) == [("sp-membership-refresh", None)]


def test_plan_walks_a_drive_daily_and_after_an_open_gap():
    daily = plan_dispatch([_row(walk_finished_at=NOW - timedelta(hours=25))], NOW, access_settings())
    gap = plan_dispatch([_row(acl_gap_since=NOW)], NOW, access_settings())
    running = plan_dispatch([_row(acl_gap_since=NOW, walk_running=True)], NOW, access_settings())
    assert [i.trigger for i in daily if i.kind == "sp-acl-walk"] == ["daily"]
    assert [i.trigger for i in gap if i.kind == "sp-acl-walk"] == ["gap"]
    assert not [i for i in running if i.kind == "sp-acl-walk"]


def test_plan_drive_behind_and_stale_backstop_and_due_reconcile():
    behind = _row(requested_gen=4)
    assert ("sp-delta", "d1") in _kinds(plan_dispatch([behind], NOW, access_settings()))
    assert ("sp-content-delta", "d1") in _kinds(plan_dispatch([behind], NOW, access_settings()))
    stale = plan_dispatch([_row(acl_read_at=NOW - timedelta(minutes=6))], NOW, access_settings())
    assert [(i.kind, i.request_delta) for i in stale if i.kind == "sp-delta"] == [("sp-delta", True)]
    due = plan_dispatch([_row(reconciled_at=NOW - timedelta(hours=4))], NOW, access_settings())
    assert ("sp-reconcile", "d1") in _kinds(due)


def test_plan_collection_mode_emits_no_content_intent():
    behind = _row(requested_gen=4, content_managed=False, content_read_at=None)
    kinds = _kinds(plan_dispatch([behind], NOW, access_settings()))
    assert ("sp-delta", "d1") in kinds and ("sp-content-delta", "d1") not in kinds


def test_plan_a_drive_whose_content_stream_never_ran_gets_a_content_job():
    assert ("sp-content-delta", "d1") in _kinds(plan_dispatch([_row(content_read_at=None)], NOW, access_settings()))


def test_plan_gap_restarts_the_walk_unless_one_is_running():
    gap = NOW - timedelta(minutes=30)
    assert ("sp-acl-walk", "d1") in _kinds(plan_dispatch([_row(acl_gap_since=gap)], NOW, access_settings()))
    running = plan_dispatch([_row(acl_gap_since=gap, walk_running=True)], NOW, access_settings())
    assert ("sp-acl-walk", "d1") not in _kinds(running)


def _make_drive(pg_env, drive_id: str, *, managed: bool = True, **columns) -> None:  # noqa: F811
    if source_connections_repo().get("c1") is None:
        source_connections_repo().create(id="c1", name="Site c1", source_type="sharepoint", config={})
    sharepoint_acl_repo().ensure_drive("c1", drive_id, "site", "https://example.test")
    values = {"delta_synced_at": NOW if managed else None, "acl_read_at": datetime.now(UTC), **columns}
    sets = ", ".join(f"{name} = :{name}" for name in values)
    with pg_env.begin() as conn:
        conn.execute(
            sa.text(f"UPDATE sp_drives SET {sets} WHERE connection_id = 'c1' AND drive_id = :d"),
            {**values, "d": drive_id},
        )


def _live(pg_env) -> list[tuple[str, int]]:  # noqa: F811
    with pg_env.connect() as conn:
        return [
            (k, n)
            for k, n in conn.execute(
                sa.text(
                    "SELECT kind, count(*) FROM jobs WHERE status IN ('queued','running') "
                    "AND kind LIKE 'sp-%' GROUP BY kind ORDER BY kind"
                )
            )
        ]


def test_a_drive_behind_gets_a_job_and_a_second_pass_does_not_double_it(pg_env, monkeypatch):  # noqa: F811
    monkeypatch.setattr("src.sharepoint_access.read_model.current", lambda: "document")
    _make_drive(
        pg_env,
        "d1",
        requested_gen=2,
        completed_gen=1,
        reconciled_at=datetime.now(UTC),
        content_read_at=datetime.now(UTC),
    )
    run_dispatch()
    run_dispatch()
    live = dict(_live(pg_env))
    assert live["sp-delta"] == 1 and live["sp-content-delta"] == 1 and live["sp-membership-refresh"] == 1


def test_an_unmanaged_drive_gets_nothing(pg_env):  # noqa: F811
    _make_drive(pg_env, "d1", managed=False, requested_gen=2, completed_gen=1)
    assert run_dispatch()["intents"] == 0
    assert _live(pg_env) == []


def test_a_gap_with_no_live_walk_restarts_the_walk(pg_env):  # noqa: F811
    _make_drive(pg_env, "d1", acl_gap_since=datetime.now(UTC), reconciled_at=datetime.now(UTC))
    run_dispatch()
    assert dict(_live(pg_env))["sp-acl-walk"] == 1
    run_dispatch()
    assert dict(_live(pg_env))["sp-acl-walk"] == 1


def test_a_walk_that_died_without_finishing_is_queued_again(pg_env):  # noqa: F811
    _make_drive(pg_env, "d1", reconciled_at=datetime.now(UTC))
    with pg_env.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE sp_drives SET acl_gap_since = now(), walk_started_at = now(), "
                "walk_finished_at = now() - interval '1 hour' WHERE drive_id = 'd1'"
            )
        )
    run_dispatch()
    assert dict(_live(pg_env))["sp-acl-walk"] == 1


def test_a_missing_membership_chain_is_restarted_and_a_live_one_is_kept(pg_env):  # noqa: F811
    _make_drive(pg_env, "d1", reconciled_at=datetime.now(UTC))
    assert "sp-membership-refresh" not in dict(_live(pg_env))
    run_dispatch()
    run_dispatch()
    assert dict(_live(pg_env))["sp-membership-refresh"] == 1


def test_a_full_refresh_asked_while_one_runs_is_queued_again(pg_env):  # noqa: F811
    first = jobs.enqueue_acl_refresh("c1", "d1", all_sets=True)
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET status = 'running' WHERE id = :i"), {"i": first["id"]})

    again = jobs.enqueue_acl_refresh("c1", "d1", all_sets=True)
    third = jobs.enqueue_acl_refresh("c1", "d1", all_sets=True)
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET status = 'running' WHERE id = :i"), {"i": again["id"]})
    fourth = jobs.enqueue_acl_refresh("c1", "d1", all_sets=True)

    assert again["id"] != first["id"] and third["id"] == again["id"]
    assert fourth["id"] not in (first["id"], again["id"]) and fourth["deduped"] is False


def test_only_one_long_sharepoint_job_runs_at_a_time(pg_env):  # noqa: F811
    from app.coordination import coordination
    from app.worker.registry import Deferred

    ran: list[str] = []
    backend = coordination()
    assert backend.lease_acquire(jobs.LONG_WORK_SLOT, "other", ttl_s=60)
    try:
        blocked = jobs.run_one_at_a_time(lambda p: ran.append("blocked"), {})
    finally:
        backend.lease_release(jobs.LONG_WORK_SLOT, "other")
    done = jobs.run_one_at_a_time(lambda p: ran.append("ran") or "ok", {})

    assert isinstance(blocked, Deferred) and done == "ok" and ran == ["ran"]


def test_a_long_job_keeps_its_slot_past_the_lease(pg_env, monkeypatch):  # noqa: F811
    import threading

    from app.coordination import coordination

    backend = coordination()
    renewed = threading.Event()
    real_renew = backend.lease_renew

    def renew(*args, **kwargs):
        held = real_renew(*args, **kwargs)
        renewed.set()
        return held

    monkeypatch.setattr(jobs, "LONG_WORK_RENEW_S", 0.01)
    monkeypatch.setattr(backend, "lease_renew", renew)

    def long_job(_payload):
        assert renewed.wait(timeout=10)
        return backend.lease_acquire(jobs.LONG_WORK_SLOT, "second", ttl_s=60)

    assert jobs.run_one_at_a_time(long_job, {}) is False


def test_job_keys_are_per_drive(pg_env):  # noqa: F811
    first = jobs.enqueue_acl_delta("c1", "d1")
    second = jobs.enqueue_acl_delta("c1", "d2")
    assert first["id"] != second["id"] and jobs.enqueue_acl_delta("c1", "d1")["deduped"] is True


@pytest.fixture
def refreshed(graph, pg_env, monkeypatch):  # noqa: F811
    source_connections_repo().create(id="conn1", name="Site conn1", source_type="sharepoint", config=CONFIG)
    _run_walk("conn1", DRIVE)
    monkeypatch.setattr(acl_refresh, "load_connection", lambda _cid: {"id": "conn1", "config": CONFIG})
    monkeypatch.setattr(acl_refresh, "resolve_sharepoint_settings", lambda _c: SETTINGS)
    monkeypatch.setattr(
        acl_refresh, "access_http", lambda s: AccessHttp(s, transport=httpx.MockTransport(graph.handler))
    )
    return graph


def _set_row(pg_env, root: str):  # noqa: F811
    with pg_env.connect() as conn:
        return conn.execute(
            sa.text("SELECT version, last_attempt_status FROM sp_acl_sets WHERE root_item_id = :r"), {"r": root}
        ).one()


def test_refresh_skips_a_set_changed_between_read_and_write(refreshed, pg_env, monkeypatch):  # noqa: F811
    real = acl_refresh.read_acl_sets

    async def read_then_bump(*args, **kwargs):
        result = await real(*args, **kwargs)
        with pg_env.begin() as conn:
            conn.execute(sa.text("UPDATE sp_acl_sets SET version = version + 1 WHERE root_item_id = 'folder-b'"))
        return result

    monkeypatch.setattr(acl_refresh, "read_acl_sets", read_then_bump)
    stats = asyncio.run(acl_refresh.run_acl_refresh("conn1", DRIVE, all_sets=True))
    assert stats["skipped_changed_meanwhile"] >= 1
    assert _set_row(pg_env, "folder-b")[0] == 2


def test_refresh_failed_read_keeps_the_version_and_records_the_attempt(refreshed, pg_env, monkeypatch):  # noqa: F811
    async def failing(http, drive_id, candidates, root_id, tenant_id, site_id):
        return (
            {c: AclSetRead(c, None, failed=True, error="/permissions answered HTTP 500") for c in candidates},
            BatchStats(),
            [],
        )

    before = _set_row(pg_env, "folder-b")[0]
    monkeypatch.setattr(acl_refresh, "read_acl_sets", failing)
    stats = asyncio.run(acl_refresh.run_acl_refresh("conn1", DRIVE, all_sets=True))
    assert stats["failed"] >= 1
    assert _set_row(pg_env, "folder-b") == (before, "failed")


def test_a_refresh_that_cannot_reach_graph_records_the_failed_attempt(refreshed, pg_env, monkeypatch):  # noqa: F811
    from connectors.sharepoint.graph_client import SharePointGraphError

    async def unreachable(*_a, **_k):
        raise SharePointGraphError("All connection attempts failed")

    monkeypatch.setattr(acl_refresh, "drive_site", unreachable)
    with pytest.raises(SharePointGraphError):
        asyncio.run(acl_refresh.run_acl_refresh("conn1", DRIVE, all_sets=True))

    with pg_env.connect() as conn:
        statuses = {r[0] for r in conn.execute(sa.text("SELECT last_attempt_status FROM sp_acl_sets"))}
    assert statuses == {"failed"}


def test_the_dispatcher_refreshes_stale_sets_and_retries_a_failed_attempt_after_the_backoff(refreshed, pg_env):  # noqa: F811
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE sp_drives SET reconciled_at = now(), acl_read_at = now()"))
        conn.execute(
            sa.text(
                "UPDATE sp_acl_sets SET fetched_at = now() - interval '2 days', "
                "last_attempt_status = 'failed', last_attempt_at = now() - interval '5 minutes'"
            )
        )
    run_dispatch()
    assert "sp-acl-refresh" not in dict(_live(pg_env))
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE sp_acl_sets SET last_attempt_at = now() - interval '20 minutes'"))
    run_dispatch()
    assert dict(_live(pg_env))["sp-acl-refresh"] == 1


def test_refresh_of_a_root_that_now_inherits_rebinds_its_files_to_the_parent(refreshed, pg_env):  # noqa: F811
    from tests.db_pg.test_sharepoint_walk_pg import _perm

    refreshed.permissions["folder-b"] = [_perm("p-g", {"group": {"id": "group-oid"}}, inherited=True)]
    stats = asyncio.run(acl_refresh.run_acl_refresh("conn1", DRIVE, all_sets=True))
    assert stats["inherited"] == 1
    with pg_env.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM sp_acl_sets WHERE root_item_id = 'folder-b'")).scalar() == 0
        bound_to = conn.execute(
            sa.text(
                "SELECT s.root_item_id FROM sp_file_bindings b JOIN sp_acl_sets s ON s.id = b.acl_set_id "
                "WHERE b.corpus_file_id = 'f_b'"
            )
        ).scalar()
    assert bound_to == "root"


def test_an_inherited_root_changed_after_the_read_is_kept(refreshed, pg_env, monkeypatch):  # noqa: F811
    from tests.db_pg.test_sharepoint_walk_pg import _perm

    refreshed.permissions["folder-b"] = [_perm("p-g", {"group": {"id": "group-oid"}}, inherited=True)]
    real = acl_refresh.read_acl_sets

    async def read_then_bump(*args, **kwargs):
        result = await real(*args, **kwargs)
        with pg_env.begin() as conn:
            conn.execute(sa.text("UPDATE sp_acl_sets SET version = version + 1 WHERE root_item_id = 'folder-b'"))
        return result

    monkeypatch.setattr(acl_refresh, "read_acl_sets", read_then_bump)
    stats = asyncio.run(acl_refresh.run_acl_refresh("conn1", DRIVE, all_sets=True))
    assert stats["inherited"] == 0
    assert _set_row(pg_env, "folder-b")[0] == 2


def _bound_root(pg_env, file_id: str) -> tuple[str, str]:  # noqa: F811
    with pg_env.connect() as conn:
        return tuple(
            conn.execute(
                sa.text(
                    "SELECT s.root_item_id, b.binding_state FROM sp_file_bindings b "
                    "JOIN sp_acl_sets s ON s.id = b.acl_set_id WHERE b.corpus_file_id = :f"
                ),
                {"f": file_id},
            ).one()
        )


def test_refresh_finds_a_folder_that_broke_inheritance_above_a_bound_file(refreshed, pg_env):  # noqa: F811
    from tests.db_pg.test_sharepoint_walk_pg import _perm

    assert _bound_root(pg_env, "f_plain") == ("root", "verified")
    refreshed.permissions["folder-a"] = [_perm("p-only", {"user": {"id": "only-oid"}})]

    stats = asyncio.run(acl_refresh.run_acl_refresh("conn1", DRIVE, all_sets=True))

    assert stats["new_roots"] == 1 and stats["ancestor_folders"] == 3
    assert _bound_root(pg_env, "f_plain") == ("folder-a", "verified")
    assert _bound_root(pg_env, "f_b") == ("folder-b", "verified")


def test_the_path_phase_commits_before_the_rest_is_read(refreshed, pg_env, monkeypatch):  # noqa: F811
    from tests.db_pg.test_sharepoint_walk_pg import _perm

    refreshed.permissions["folder-a"] = [_perm("p-only", {"user": {"id": "only-oid"}})]
    with pg_env.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO sp_acl_sets (connection_id, drive_id, root_item_id, parent_acl_set_id, version, status) "
                "SELECT connection_id, drive_id, 'folder-off-path', id, 1, 'ok' FROM sp_acl_sets "
                "WHERE root_item_id = 'root'"
            )
        )
    real = acl_refresh.read_acl_sets
    calls: list[list[str]] = []

    async def second_read_fails(http, drive_id, candidates, *rest):
        calls.append(sorted(candidates))
        if len(calls) == 2:
            raise RuntimeError("graph down")
        return await real(http, drive_id, candidates, *rest)

    monkeypatch.setattr(acl_refresh, "read_acl_sets", second_read_fails)
    with pytest.raises(RuntimeError):
        asyncio.run(acl_refresh.run_acl_refresh("conn1", DRIVE, all_sets=True))

    assert "folder-a" in calls[0] and calls[1] == ["folder-off-path"]
    assert _bound_root(pg_env, "f_plain") == ("folder-a", "verified")


def test_the_path_phase_runs_inline_when_small_and_as_a_priority_job_otherwise(refreshed, pg_env, monkeypatch):  # noqa: F811
    from app.worker import kinds_sharepoint_access as kinds
    from tests.db_pg.test_sharepoint_walk_pg import _perm

    refreshed.permissions["folder-a"] = [_perm("p-only", {"user": {"id": "only-oid"}})]
    inline = kinds._path_phase_inline("conn1", DRIVE)
    assert inline["inline"] is True and inline["new_roots"] == 1
    assert _bound_root(pg_env, "f_plain") == ("folder-a", "verified")

    monkeypatch.setattr(acl_refresh, "INLINE_PATH_READS", 1)
    declined = kinds._path_phase_inline("conn1", DRIVE)
    assert declined["inline"] is False and declined["permission_reads"] == 0
    with pg_env.connect() as conn:
        queued = conn.execute(
            sa.text(
                "SELECT CAST(payload_json AS jsonb)->>'phase', priority FROM jobs "
                "WHERE kind = 'sp-acl-refresh' AND status = 'queued' ORDER BY priority"
            )
        ).all()
    assert [tuple(r) for r in queued] == [("rest", 0), ("both", 10)]


def test_a_refresh_over_its_time_budget_continues_in_a_new_run(refreshed, pg_env, monkeypatch):  # noqa: F811
    from tests.db_pg.test_sharepoint_walk_pg import _perm

    refreshed.permissions["folder-a"] = [_perm("p-only", {"user": {"id": "only-oid"}})]
    monkeypatch.setattr(acl_refresh, "_chunk_size", lambda: 1)
    monkeypatch.setattr(acl_refresh, "RUN_BUDGET_S", -1.0)

    first = asyncio.run(acl_refresh.run_acl_refresh("conn1", DRIVE, all_sets=True, priority=10))
    assert first["permission_reads"] == 1 and first["continued"]["stage"] == "path"

    runs = 1
    while True:
        with pg_env.connect() as conn:
            job = conn.execute(
                sa.text(
                    "SELECT id, payload_json, priority FROM jobs WHERE kind = 'sp-acl-refresh' "
                    "AND status = 'queued' AND idempotency_key LIKE '%:cont:%' ORDER BY created_at DESC LIMIT 1"
                )
            ).one_or_none()
        if job is None:
            break
        assert job.priority == 10
        payload = json.loads(job.payload_json)
        with pg_env.begin() as conn:
            conn.execute(sa.text("UPDATE jobs SET status = 'done' WHERE id = :i"), {"i": job.id})
        asyncio.run(
            acl_refresh.run_acl_refresh(
                "conn1", DRIVE, all_sets=True, stage=payload["stage"], after=payload["after"], priority=10
            )
        )
        runs += 1
        assert runs < 20

    assert runs > 3
    assert _bound_root(pg_env, "f_plain") == ("folder-a", "verified")


def test_a_due_refresh_continues_as_a_due_refresh(refreshed, pg_env, monkeypatch):  # noqa: F811
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE sp_acl_sets SET fetched_at = now() - interval '1 day'"))
    monkeypatch.setattr(acl_refresh, "_chunk_size", lambda: 1)
    monkeypatch.setattr(acl_refresh, "RUN_BUDGET_S", -1.0)

    stats = asyncio.run(acl_refresh.run_acl_refresh("conn1", DRIVE))

    assert stats["continued"]["stage"] == "rest" and stats["ancestor_folders"] == 0
    with pg_env.connect() as conn:
        payload = conn.execute(
            sa.text("SELECT payload_json FROM jobs WHERE kind = 'sp-acl-refresh' AND status = 'queued'")
        ).scalar_one()
    assert json.loads(payload)["all"] is False


def _change(kind: str, change_type: int, **ids) -> dict:
    return {"__metadata": {"type": kind}, "ChangeType": change_type, "ChangeToken": {"StringValue": "t-next"}, **ids}


def test_the_change_log_applies_a_folder_that_broke_inheritance(refreshed, pg_env):  # noqa: F811
    from tests.db_pg.test_sharepoint_walk_pg import _perm

    refreshed.permissions["folder-a"] = [_perm("p-only", {"user": {"id": "only-oid"}})]
    refreshed.changes = [_change("SP.ChangeItem", 17, ListId="LIST-GUID", ItemId=7)]

    stats = asyncio.run(acl_refresh.run_changelog("conn1", DRIVE, token="1;1;site-guid;1;-1"))

    assert (stats["status"], stats["new_roots"], stats["permission_reads"]) == ("ok", 1, 1)
    assert _bound_root(pg_env, "f_plain") == ("folder-a", "verified")


def test_a_library_level_change_still_applies_item_rows_and_asks_for_the_known_set_refresh(refreshed, pg_env):  # noqa: F811
    from tests.db_pg.test_sharepoint_walk_pg import _perm

    refreshed.permissions["folder-a"] = [_perm("p-only", {"user": {"id": "only-oid"}})]
    refreshed.changes = [
        _change("SP.ChangeList", 17, ListId="list-guid"),
        _change("SP.ChangeItem", 17, ListId="list-guid", ItemId=7),
    ]

    stats = asyncio.run(acl_refresh.run_changelog("conn1", DRIVE, token="1;1;site-guid;1;-1"))

    assert (stats["status"], stats["known_refresh"], stats["new_roots"]) == ("ok", "list_level", 1)
    assert _bound_root(pg_env, "f_plain") == ("folder-a", "verified")


def test_a_binding_moved_after_the_refresh_read_is_not_overwritten(refreshed, pg_env, monkeypatch):  # noqa: F811
    from tests.db_pg.test_sharepoint_walk_pg import _perm

    refreshed.permissions["folder-a"] = [_perm("p-only", {"user": {"id": "only-oid"}})]
    real = acl_refresh.read_acl_sets

    async def read_then_move(*args, **kwargs):
        result = await real(*args, **kwargs)
        with pg_env.begin() as conn:
            conn.execute(sa.text("UPDATE sp_drives SET binding_version = binding_version + 1"))
            conn.execute(
                sa.text(
                    "UPDATE sp_file_bindings SET binding_version = (SELECT binding_version FROM sp_drives), "
                    "acl_set_id = (SELECT id FROM sp_acl_sets WHERE root_item_id = 'folder-b') "
                    "WHERE corpus_file_id = 'f_plain'"
                )
            )
        return result

    monkeypatch.setattr(acl_refresh, "read_acl_sets", read_then_move)
    stats = asyncio.run(acl_refresh.run_acl_refresh("conn1", DRIVE, all_sets=True))

    assert stats["new_roots"] == 1
    assert _bound_root(pg_env, "f_plain") == ("folder-b", "verified")
    assert dict(_live(pg_env))["sp-acl-refresh"] == 1


def test_a_failed_ancestor_read_schedules_another_refresh(refreshed, pg_env):  # noqa: F811
    refreshed.permissions["folder-a"] = []

    stats = asyncio.run(acl_refresh.run_acl_refresh("conn1", DRIVE, all_sets=True))

    assert stats["ancestor_retry"] is True and stats["new_roots"] == 0
    assert dict(_live(pg_env))["sp-acl-refresh"] == 1


def test_a_walk_commit_keeps_a_root_a_refresh_found_after_the_walk_read(refreshed, pg_env, monkeypatch):  # noqa: F811
    from connectors.sharepoint.access import walk as walk_module
    from tests.db_pg.test_sharepoint_walk_pg import _perm

    real = walk_module._read_chunk

    async def read_then_refresh(*args, **kwargs):
        result = await real(*args, **kwargs)
        monkeypatch.setattr(walk_module, "_read_chunk", real)
        refreshed.permissions["folder-a"] = [_perm("p-only", {"user": {"id": "only-oid"}})]
        await acl_refresh.run_acl_refresh("conn1", DRIVE, all_sets=True)
        return result

    monkeypatch.setattr(walk_module, "_read_chunk", read_then_refresh)
    _run_walk("conn1", DRIVE)

    assert _bound_root(pg_env, "f_plain") == ("folder-a", "verified")


def test_a_drive_behind_in_collection_mode_gets_the_acl_job_only(pg_env, monkeypatch):  # noqa: F811
    monkeypatch.setattr("src.sharepoint_access.read_model.current", lambda: "collection")
    _make_drive(pg_env, "d1", requested_gen=2, completed_gen=1, reconciled_at=datetime.now(UTC), content_read_at=NOW)
    run_dispatch()
    live = dict(_live(pg_env))
    assert live["sp-delta"] == 1 and "sp-content-delta" not in live
    with pg_env.connect() as conn:
        assert conn.execute(sa.text("SELECT content_read_at FROM sp_drives WHERE drive_id = 'd1'")).scalar() is None


def test_a_removed_connection_gets_no_jobs_and_its_access_state_is_dropped(pg_env):  # noqa: F811
    from app.worker.kinds_sharepoint_access import run_sp_delta, run_sp_membership_refresh

    _make_drive(pg_env, "d1", requested_gen=2, completed_gen=1, acl_gap_since=datetime.now(UTC))
    _make_drive(pg_env, "d2", requested_gen=2, completed_gen=1)
    sharepoint_state_repo().put("gone-earlier", "crawl", {"cursor": "x"})
    with pg_env.begin() as conn:
        conn.execute(sa.text("DELETE FROM source_connections WHERE id = 'c1'"))

    summary = run_dispatch()

    assert summary["removed_connections"] == ["c1", "gone-earlier"] and summary["intents"] == 0
    assert _live(pg_env) == []
    with pg_env.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM sp_drives")).scalar() == 0
        assert conn.execute(sa.text("SELECT count(*) FROM sharepoint_connection_state")).scalar() == 0
    assert run_sp_membership_refresh({"connection_id": "c1"})["status"] == "connection_removed"
    assert run_sp_delta({"connection_id": "c1", "drive_id": "d1"})["status"] == "connection_removed"
    assert _live(pg_env) == []


def test_removing_a_connection_drops_only_its_own_access_state(pg_env):  # noqa: F811
    from src.sharepoint_access.connection_removal import remove_connection_state

    _make_drive(pg_env, "d1")
    source_connections_repo().create(id="c2", name="Site c2", source_type="sharepoint", config={})
    sharepoint_acl_repo().ensure_drive("c2", "d9", "site", "https://example.test")
    with pg_env.begin() as conn:
        for cid in ("c1", "c2"):
            conn.execute(
                sa.text(
                    "INSERT INTO sp_site_group_snapshots (connection_id, site_id, group_id, generation, status) "
                    "VALUES (:c, 'site', 'g1', 1, 'ok')"
                ),
                {"c": cid},
            )

    remove_connection_state(source_connections_repo().get("c1"))

    with pg_env.connect() as conn:
        drives = conn.execute(sa.text("SELECT connection_id FROM sp_drives")).scalars().all()
        groups = conn.execute(sa.text("SELECT connection_id FROM sp_site_group_snapshots")).scalars().all()
    assert drives == ["c2"] and groups == ["c2"]


@pytest.mark.timeout(60)
def test_a_delta_request_skips_a_drive_whose_row_a_commit_holds(pg_env, tmp_path, monkeypatch):  # noqa: F811
    from app.secrets import _state_dir
    from src.repositories import sharepoint_drive_sync_repo

    monkeypatch.setenv("STATE_DIR", str(tmp_path / "state"))
    overlay = _state_dir() / "instance.yaml"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text("sharepoint:\n  access:\n    drive_lock_wait_ms: 200\n")
    _make_drive(pg_env, "d1", requested_gen=5, completed_gen=5)
    repo = sharepoint_drive_sync_repo()
    with pg_env.connect() as holder:
        tx = holder.begin()
        holder.execute(sa.text("SELECT 1 FROM sp_drives WHERE connection_id = 'c1' AND drive_id = 'd1' FOR UPDATE"))
        assert repo.request_delta("c1", "d1") is None
        tx.rollback()
    assert repo.request_delta("c1", "d1") == 6
