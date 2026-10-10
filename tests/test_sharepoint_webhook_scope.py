from __future__ import annotations

import sys
import types
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from connectors.sharepoint import change_scope

BASE = "/api/webhooks/sharepoint"
DRIVE = "b!drive-one"
FOLDER = "01FOLDERSCOPE"
SECRET = "s3cr3t-value-0123456789abcdef"
CURSOR = "https://graph.microsoft.com/v1.0/drives/b!drive-one/root/delta(token='cursor-1')"
NEXT_CURSOR = "https://graph.microsoft.com/v1.0/drives/b!drive-one/root/delta(token='cursor-2')"


def _get_value(config: dict):
    def _get(*keys, default=None):
        current = config
        for key in keys:
            if isinstance(current, dict) and key in current:
                current = current[key]
            else:
                return default
        return current

    return _get


@pytest.fixture(autouse=True)
def _environment(monkeypatch):
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "1")
    monkeypatch.setitem(sys.modules, "pypdfium2", types.ModuleType("pypdfium2"))
    monkeypatch.setitem(sys.modules, "markitdown", types.ModuleType("markitdown"))


@pytest.fixture
def instance_config(monkeypatch):
    def apply(extraction: dict[str, Any] | None = None) -> None:
        config = {"sharepoint": {"enabled": True}, "extraction": {"timeout_s": 60, **(extraction or {})}}
        monkeypatch.setattr("app.instance_config.get_value", _get_value(config))

    apply()
    return apply


class _Graph:
    def __init__(self) -> None:
        self.pages: list[Any] = []
        self.calls: list[str | None] = []

    def queue(self, *pages: Any) -> None:
        self.pages.extend(pages)

    async def __call__(self, access_token: str, drive_id: str, link: str | None = None) -> dict[str, Any]:
        self.calls.append(link)
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return page


@pytest.fixture
def graph(monkeypatch):
    fake = _Graph()

    async def _token(connection):
        return "tok"

    async def _no_item(access_token, drive_id, item_id):
        raise change_scope.SharePointGraphError("lookup not expected", status_code=404)

    monkeypatch.setattr(change_scope, "_graph_token", _token)
    monkeypatch.setattr(change_scope.graph_client, "get_drive_delta_page", fake)
    monkeypatch.setattr(change_scope.graph_client, "get_drive_item", _no_item)
    return fake


@pytest.fixture
def connection(seeded_app):
    from src.repositories import source_connections_repo

    client, token = seeded_app["client"], seeded_app["admin_token"]
    resp = client.post(
        "/api/admin/source-connections",
        json={
            "name": "scope-filter-conn",
            "source_type": "sharepoint",
            "config": {"tenant_id": "tenant-1", "client_id": "client-1"},
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 201, resp.text
    connection_id = resp.json()["id"]
    repo = source_connections_repo()
    repo.config_patch(
        connection_id,
        {
            "webhook_secret": SECRET,
            "scopes": [{"source_scope_id": FOLDER, "drive_id": DRIVE, "collection_id": "col-1"}],
            "webhook_subscriptions": [
                {"drive_id": DRIVE, "subscription_id": "sub-1", "expires_at": None, "client_state_hash": None}
            ],
        },
    )
    repo.merge_extraction(connection_id, {"webhook_delta_cursors": {DRIVE: CURSOR}})
    return connection_id


def _notify(client, connection_id: str, **overrides: Any):
    notification = {
        "subscriptionId": "sub-1",
        "clientState": SECRET,
        "changeType": "updated",
        "resource": f"drives/{DRIVE}/root",
        **overrides,
    }
    response = client.post(f"{BASE}/{connection_id}", json={"value": [notification]})
    assert response.status_code == 202
    return response


def _jobs(connection_id: str) -> list[dict[str, Any]]:
    from src.repositories import jobs_repo

    return [
        job
        for job in jobs_repo().list(kind="corpus-extraction")
        if job["payload_json"] == {"connection_id": connection_id}
    ]


def _extraction(connection_id: str) -> dict[str, Any]:
    from src.repositories import source_connections_repo

    return ((source_connections_repo().get(connection_id).get("config") or {}).get("extraction")) or {}


def _received_audit(connection_id: str) -> list[dict[str, Any]]:
    from src.repositories import audit_repo

    rows, _cursor = audit_repo().query(
        action="webhook.sharepoint_received", resource=f"source_connection:{connection_id}", limit=50
    )
    return rows


def _params(row: dict[str, Any]) -> dict[str, Any]:
    import json

    params = row.get("params")
    return json.loads(params) if isinstance(params, str) else (params or {})


def _delta(*items: dict[str, Any], link: str = NEXT_CURSOR) -> dict[str, Any]:
    return {"value": list(items), "@odata.deltaLink": link}


OUT_OF_SCOPE_CHAIN = [{"id": "ROOT", "root": {}}, {"id": "OTHER", "parentReference": {"id": "ROOT"}}]
IN_SCOPE_CHAIN = [
    {"id": "ROOT", "root": {}},
    {"id": FOLDER, "parentReference": {"id": "ROOT"}},
    {"id": "FILE", "parentReference": {"id": FOLDER}},
]


class TestScopeFilter:
    def test_out_of_scope_change_starts_no_crawl(self, seeded_app, instance_config, graph, connection):
        graph.queue(_delta(*OUT_OF_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert _jobs(connection) == []
        assert graph.calls == [CURSOR]

    def test_out_of_scope_change_still_advances_the_cursor(self, seeded_app, instance_config, graph, connection):
        graph.queue(_delta(*OUT_OF_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert _extraction(connection)["webhook_delta_cursors"] == {DRIVE: NEXT_CURSOR}

    def test_in_scope_change_starts_a_crawl(self, seeded_app, instance_config, graph, connection):
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert len(_jobs(connection)) == 1
        assert _extraction(connection)["webhook_delta_cursors"] == {DRIVE: NEXT_CURSOR}

    def test_graph_failure_falls_back_to_a_crawl_and_keeps_the_cursor(
        self, seeded_app, instance_config, graph, connection
    ):
        graph.queue(RuntimeError("graph is down"))
        _notify(seeded_app["client"], connection)
        assert len(_jobs(connection)) == 1
        assert _extraction(connection)["webhook_delta_cursors"] == {DRIVE: CURSOR}

    def test_notification_naming_no_known_drive_falls_back_to_a_crawl(
        self, seeded_app, instance_config, graph, connection
    ):
        _notify(seeded_app["client"], connection, subscriptionId="unrecorded", resource="sites/x")
        assert len(_jobs(connection)) == 1
        assert graph.calls == []

    def test_an_unrecorded_subscription_naming_a_scope_drive_makes_no_graph_call(
        self, seeded_app, instance_config, graph, connection
    ):
        _notify(seeded_app["client"], connection, subscriptionId="forged", resource=f"drives/{DRIVE}/root")
        assert len(_jobs(connection)) == 1
        assert graph.calls == []
        params = _params(_received_audit(connection)[0])
        assert params["decision"] == "unknown"
        assert params["reasons"] == ["drive_unresolved"]

    def test_a_nested_change_is_found_through_ancestor_lookups(
        self, seeded_app, instance_config, graph, connection, monkeypatch
    ):
        graph.queue(_delta({"id": "FILE", "parentReference": {"id": "SUB"}}))
        items = _Items({"SUB": {"id": "SUB", "parentReference": {"id": FOLDER}}})
        monkeypatch.setattr(change_scope.graph_client, "get_drive_item", items)
        _notify(seeded_app["client"], connection)
        assert len(_jobs(connection)) == 1
        assert items.calls == ["SUB"]

    def test_first_notification_seeds_the_cursor(self, seeded_app, instance_config, graph, connection):
        from src.repositories import source_connections_repo

        source_connections_repo().merge_extraction(connection, {"webhook_delta_cursors": {}})
        graph.queue({"value": [], "@odata.deltaLink": NEXT_CURSOR})
        _notify(seeded_app["client"], connection)
        assert len(_jobs(connection)) == 1
        assert _extraction(connection)["webhook_delta_cursors"] == {DRIVE: NEXT_CURSOR}

    def test_a_whole_drive_scope_skips_the_graph_check(self, seeded_app, instance_config, graph, connection):
        from src.repositories import source_connections_repo

        source_connections_repo().config_patch(
            connection, {"scopes": [{"source_scope_id": DRIVE, "drive_id": DRIVE, "collection_id": "col-1"}]}
        )
        _notify(seeded_app["client"], connection)
        assert len(_jobs(connection)) == 1
        assert graph.calls == []


class _Items:
    def __init__(self, bodies: dict[str, Any]) -> None:
        self.bodies = bodies
        self.calls: list[str] = []

    async def __call__(self, access_token: str, drive_id: str, item_id: str) -> dict[str, Any]:
        self.calls.append(item_id)
        return self.bodies[item_id]


def _preexisting_job(connection_id: str, *, running: bool) -> dict[str, Any]:
    from src.repositories import jobs_repo

    job = jobs_repo().enqueue(
        "corpus-extraction",
        {"connection_id": connection_id},
        idempotency_key=f"corpus-extraction:{connection_id}",
    )
    if running:
        claimed = jobs_repo().claim_next(kinds=["corpus-extraction"], worker_id="w1", lease_seconds=60)
        assert claimed["id"] == job["id"]
        return claimed
    return job


class TestChangesDuringACrawl:
    def test_a_change_deduped_against_a_running_crawl_keeps_the_cursor(
        self, seeded_app, instance_config, graph, connection
    ):
        job = _preexisting_job(connection, running=True)
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert [j["id"] for j in _jobs(connection)] == [job["id"]]
        assert _extraction(connection)["webhook_delta_cursors"] == {DRIVE: CURSOR}
        params = _params(_received_audit(connection)[0])
        assert params["deduped"] is True
        assert params["cursor_held"] is True

    def test_the_held_delta_is_read_again_and_dispatches_once_the_crawl_is_done(
        self, seeded_app, instance_config, graph, connection
    ):
        from src.repositories import jobs_repo

        job = _preexisting_job(connection, running=True)
        graph.queue(_delta(*IN_SCOPE_CHAIN), _delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        jobs_repo().cancel(job["id"])
        _notify(seeded_app["client"], connection)
        assert graph.calls == [CURSOR, CURSOR]
        assert len([j for j in _jobs(connection) if j["id"] != job["id"]]) == 1
        assert _extraction(connection)["webhook_delta_cursors"] == {DRIVE: NEXT_CURSOR}

    def test_a_change_deduped_against_a_queued_job_advances_the_cursor(
        self, seeded_app, instance_config, graph, connection
    ):
        job = _preexisting_job(connection, running=False)
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert [j["id"] for j in _jobs(connection)] == [job["id"]]
        assert _extraction(connection)["webhook_delta_cursors"] == {DRIVE: NEXT_CURSOR}
        assert _params(_received_audit(connection)[0])["cursor_held"] is False

    def test_an_out_of_scope_change_during_a_crawl_still_advances_the_cursor(
        self, seeded_app, instance_config, graph, connection
    ):
        _preexisting_job(connection, running=True)
        graph.queue(_delta(*OUT_OF_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert _extraction(connection)["webhook_delta_cursors"] == {DRIVE: NEXT_CURSOR}


class TestAuditRow:
    def test_records_what_fired_and_the_decision(self, seeded_app, instance_config, graph, connection):
        graph.queue(_delta(*OUT_OF_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        rows = _received_audit(connection)
        assert len(rows) == 1
        params = _params(rows[0])
        assert params["subscription_ids"] == ["sub-1"]
        assert params["resources"] == [f"drives/{DRIVE}/root"]
        assert params["change_types"] == ["updated"]
        assert params["notification_count"] == 1
        assert params["decision"] == "out_of_scope"
        assert params["job_id"] is None
        assert SECRET not in str(params)

    def test_a_dispatched_row_names_the_job(self, seeded_app, instance_config, graph, connection):
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        params = _params(_received_audit(connection)[0])
        assert params["decision"] == "in_scope"
        assert params["job_id"] == _jobs(connection)[0]["id"]
        assert params["deduped"] is False

    def test_hostile_notification_fields_are_bounded(self, seeded_app, instance_config, graph, connection):
        graph.queue(_delta(*OUT_OF_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection, subscriptionId="x" * 5000, changeType={"a": 1}, resource=["y"])
        params = _params(_received_audit(connection)[0])
        assert all(len(value) <= 200 for value in params["subscription_ids"])
        assert params["change_types"] == []
        assert params["resources"] == []


class TestMinimumInterval:
    def _free_the_queue(self, connection_id: str) -> None:
        from src.repositories import jobs_repo

        for job in _jobs(connection_id):
            jobs_repo().cancel(job["id"])

    def test_a_second_crawl_is_deferred_by_the_minimum_interval(self, seeded_app, instance_config, graph, connection):
        instance_config({"webhook_min_interval_s": 900})
        graph.queue(_delta(*IN_SCOPE_CHAIN, link=NEXT_CURSOR), _delta(*IN_SCOPE_CHAIN, link=CURSOR))
        _notify(seeded_app["client"], connection)
        first = _jobs(connection)[0]
        self._free_the_queue(connection)
        _notify(seeded_app["client"], connection)
        second = [job for job in _jobs(connection) if job["id"] != first["id"]][0]
        gap = _as_utc(second["run_after"]) - _as_utc(first["run_after"])
        assert gap >= timedelta(seconds=900)

    def test_the_interval_runs_from_when_the_previous_crawl_actually_finished(
        self, seeded_app, instance_config, graph, connection
    ):
        from src.repositories import jobs_repo, source_connections_repo

        instance_config({"webhook_min_interval_s": 900})
        previous = _preexisting_job(connection, running=True)
        jobs_repo().complete(previous["id"], "w1", previous["lease_token"])
        finished_at = _as_utc(jobs_repo().get(previous["id"])["finished_at"])
        stale_stamp = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        source_connections_repo().merge_extraction(
            connection, {"webhook_last_run_after": stale_stamp, "webhook_last_job_id": previous["id"]}
        )
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        new_job = [job for job in _jobs(connection) if job["id"] != previous["id"]][0]
        assert _as_utc(new_job["run_after"]) - finished_at >= timedelta(seconds=899)

    def test_the_enqueued_job_id_is_recorded_beside_the_stamp(self, seeded_app, instance_config, graph, connection):
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert _extraction(connection)["webhook_last_job_id"] == _jobs(connection)[0]["id"]

    def test_a_zero_interval_keeps_only_the_debounce(self, seeded_app, instance_config, graph, connection):
        instance_config({"webhook_min_interval_s": 0})
        graph.queue(_delta(*IN_SCOPE_CHAIN, link=NEXT_CURSOR), _delta(*IN_SCOPE_CHAIN, link=CURSOR))
        _notify(seeded_app["client"], connection)
        first = _jobs(connection)[0]
        self._free_the_queue(connection)
        _notify(seeded_app["client"], connection)
        second = [job for job in _jobs(connection) if job["id"] != first["id"]][0]
        assert _as_utc(second["run_after"]) - _as_utc(first["run_after"]) < timedelta(seconds=60)

    def test_the_interval_defaults_to_five_minutes(self, seeded_app, instance_config, graph, connection):
        graph.queue(_delta(*IN_SCOPE_CHAIN, link=NEXT_CURSOR), _delta(*IN_SCOPE_CHAIN, link=CURSOR))
        _notify(seeded_app["client"], connection)
        first = _jobs(connection)[0]
        self._free_the_queue(connection)
        _notify(seeded_app["client"], connection)
        second = [job for job in _jobs(connection) if job["id"] != first["id"]][0]
        assert _as_utc(second["run_after"]) - _as_utc(first["run_after"]) >= timedelta(seconds=300)

    def test_a_garbage_interval_falls_back_to_the_default(self, seeded_app, instance_config, graph, connection):
        instance_config({"webhook_min_interval_s": "soon"})
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert len(_jobs(connection)) == 1


class _FinishedRuns:
    def __init__(self, finished_at: datetime) -> None:
        self.finished_at = finished_at

    def get_running(self, connection_id: str) -> None:
        return None

    def last_finished(self, connection_id: str) -> dict[str, Any]:
        return {"id": "run-parent", "finished_at": self.finished_at}


class TestShardedCrawl:
    def test_a_change_while_shards_still_crawl_starts_nothing_and_keeps_the_cursor(
        self, seeded_app, instance_config, graph, connection, monkeypatch
    ):
        monkeypatch.setattr("app.api.admin_sharepoint._extraction_run_already_in_flight", lambda _cid: "run-parent")
        monkeypatch.setattr("connectors.sharepoint.crawler._shard_children_still_live", lambda _cid: True)
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert _jobs(connection) == []
        assert _extraction(connection)["webhook_delta_cursors"] == {DRIVE: CURSOR}
        params = _params(_received_audit(connection)[0])
        assert params["run_id"] == "run-parent"
        assert params["cursor_held"] is True

    def test_a_running_row_with_no_live_work_does_not_block_a_new_crawl(
        self, seeded_app, instance_config, graph, connection, monkeypatch
    ):
        monkeypatch.setattr("app.api.admin_sharepoint._extraction_run_already_in_flight", lambda _cid: "run-stale")
        monkeypatch.setattr("connectors.sharepoint.crawler._shard_children_still_live", lambda _cid: False)
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert len(_jobs(connection)) == 1
        assert _extraction(connection)["webhook_delta_cursors"] == {DRIVE: NEXT_CURSOR}

    def test_an_unknown_shard_liveness_keeps_the_cursor_and_starts_nothing(
        self, seeded_app, instance_config, graph, connection, monkeypatch
    ):
        def _unknown(_cid: str) -> bool:
            raise RuntimeError("jobs repo down")

        monkeypatch.setattr("app.api.admin_sharepoint._extraction_run_already_in_flight", lambda _cid: "run-parent")
        monkeypatch.setattr("connectors.sharepoint.crawler._shard_children_still_live", _unknown)
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert _jobs(connection) == []
        assert _extraction(connection)["webhook_delta_cursors"] == {DRIVE: CURSOR}

    def test_the_interval_runs_from_when_the_whole_sharded_crawl_finished(
        self, seeded_app, instance_config, graph, connection, monkeypatch
    ):
        from src.repositories import jobs_repo, source_connections_repo

        instance_config({"webhook_min_interval_s": 900})
        planner = _preexisting_job(connection, running=True)
        jobs_repo().complete(planner["id"], "w1", planner["lease_token"])
        source_connections_repo().merge_extraction(
            connection,
            {
                "webhook_last_run_after": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
                "webhook_last_job_id": planner["id"],
            },
        )
        crawl_finished = datetime.now(UTC) + timedelta(minutes=20)
        monkeypatch.setattr("src.repositories.extraction_runs_repo", lambda: _FinishedRuns(crawl_finished))
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        new_job = next(job for job in _jobs(connection) if job["id"] != planner["id"])
        assert _as_utc(new_job["run_after"]) - crawl_finished >= timedelta(seconds=899)


class TestScheduledSweepIsNotPushedBack:
    def test_a_webhook_dispatch_leaves_last_run_at_alone(self, seeded_app, instance_config, graph, connection):
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        assert len(_jobs(connection)) == 1
        extraction = _extraction(connection)
        assert "last_run_at" not in extraction
        assert "last_job_id" not in extraction

    def test_a_webhook_dispatch_keeps_an_existing_last_run_at(self, seeded_app, instance_config, graph, connection):
        from src.repositories import source_connections_repo

        stamp = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
        source_connections_repo().merge_extraction(connection, {"last_run_at": stamp, "last_job_id": "earlier"})
        graph.queue(_delta(*IN_SCOPE_CHAIN))
        _notify(seeded_app["client"], connection)
        extraction = _extraction(connection)
        assert extraction["last_run_at"] == stamp
        assert extraction["last_job_id"] == "earlier"


def _as_utc(value: Any) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
