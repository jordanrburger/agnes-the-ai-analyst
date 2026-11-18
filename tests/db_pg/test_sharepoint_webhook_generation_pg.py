from __future__ import annotations

import asyncio
import datetime

import httpx
import pytest
import sqlalchemy as sa

from tests.test_sharepoint_subscriptions import (
    PUBLIC_ORIGIN,
    _config,
    _create_connection,
    _GraphRecorder,
    _patch_config,
    _scope,
)

pytestmark = pytest.mark.pg_only

RECEIVER = "/api/webhooks/sharepoint"
ADMIN = "/api/admin/sharepoint/connections"
SECRET = "s3cr3t-value-0123456789abcdef"
_LATER = (datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setattr("src.sharepoint_access.read_model.current", lambda: "document")
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "1")
    monkeypatch.setenv("AGNES_BASE_URL", PUBLIC_ORIGIN)
    monkeypatch.setenv("SHAREPOINT_CLIENT_SECRET", "cs-abc")
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    from connectors.sharepoint import graph_client as gc

    recorder = _GraphRecorder()
    monkeypatch.setattr(
        gc, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(recorder), timeout=10)
    )
    client, token = seeded_app_both["client"], seeded_app_both["admin_token"]
    conn_id = _create_connection(client, token)
    _patch_config(
        conn_id,
        {
            "auth_method": "client_secret",
            "scopes": [_scope("drive-managed"), _scope("drive-legacy")],
            "webhook_subscriptions": [
                {"drive_id": "drive-managed", "subscription_id": "sub-m", "expires_at": _LATER},
                {"drive_id": "drive-legacy", "subscription_id": "sub-l", "expires_at": _LATER},
            ],
        },
    )
    from connectors.sharepoint.webhook_secret import set_webhook_secret
    from src.db_pg import get_engine
    from src.repositories import sharepoint_acl_repo

    set_webhook_secret(conn_id, SECRET)
    for drive in ("drive-managed", "drive-legacy"):
        sharepoint_acl_repo().ensure_drive(conn_id, drive, "site", "https://example.test")
    return {
        "client": client,
        "token": token,
        "conn_id": conn_id,
        "recorder": recorder,
        "engine": get_engine(),
        "monkeypatch": monkeypatch,
    }


def _forget_deletion(conn_id: str) -> None:
    from connectors.sharepoint.webhook_secret import deleted_marker_name
    from src.repositories import system_secrets_repo

    system_secrets_repo().delete(deleted_marker_name(conn_id))


def _set_read_model(world, mode: str) -> None:
    world["monkeypatch"].setattr("src.sharepoint_access.read_model.current", lambda: mode)


def _mark_managed(world, drive_id: str) -> None:
    with world["engine"].begin() as conn:
        conn.execute(
            sa.text("UPDATE sp_drives SET delta_synced_at = now() WHERE drive_id = :d"),
            {"d": drive_id},
        )


def _requested_gen(world, drive_id: str) -> int:
    with world["engine"].connect() as conn:
        return conn.execute(
            sa.text("SELECT requested_gen FROM sp_drives WHERE drive_id = :d"), {"d": drive_id}
        ).scalar_one()


def _kinds(world) -> dict[str, list[str]]:
    from src.repositories import jobs_repo

    return {
        kind: [j["idempotency_key"] for j in jobs_repo().list(kind=kind)]
        for kind in ("sp-delta", "sp-content-delta", "sp-membership-part")
    }


def _notify(world, subscription_id: str) -> httpx.Response:
    return world["client"].post(
        f"{RECEIVER}/{world['conn_id']}",
        json={"value": [{"clientState": SECRET, "subscriptionId": subscription_id, "resource": "r"}]},
    )


def test_notification_for_a_managed_drive_bumps_the_generation_and_queues_both_streams(world):
    _mark_managed(world, "drive-managed")
    before = _requested_gen(world, "drive-managed")

    assert _notify(world, "sub-m").status_code == 202

    conn_id = world["conn_id"]
    assert _requested_gen(world, "drive-managed") == before + 1
    assert _kinds(world) == {
        "sp-delta": [f"sp-delta:{conn_id}:drive-managed"],
        "sp-content-delta": [f"sp-content-delta:{conn_id}:drive-managed"],
        "sp-membership-part": [f"sp-membership-part:{conn_id}:site:site:webhook"],
    }
    assert world["recorder"].creates == []


def test_a_burst_of_notifications_queues_one_site_group_refresh_until_it_runs(world):
    from src.repositories import jobs_repo

    _mark_managed(world, "drive-managed")
    for _ in range(3):
        assert _notify(world, "sub-m").status_code == 202
    [queued] = jobs_repo().list(kind="sp-membership-part")
    assert queued["payload_json"]["part"] == {"kind": "site", "site_id": "site"}
    assert queued["run_after"] > queued["created_at"]

    with world["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET status = 'running' WHERE id = :id"), {"id": queued["id"]})
    assert _notify(world, "sub-m").status_code == 202
    assert _notify(world, "sub-m").status_code == 202

    keys = sorted(j["idempotency_key"] for j in jobs_repo().list(kind="sp-membership-part"))
    site_key = f"sp-membership-part:{world['conn_id']}:site:site:webhook"
    assert keys == [site_key, f"{site_key}:again"]

    with world["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET status = 'done' WHERE id = :id"), {"id": queued["id"]})
    assert _notify(world, "sub-m").status_code == 202

    queued_now = jobs_repo().list(kind="sp-membership-part", status="queued")
    assert [j["idempotency_key"] for j in queued_now] == [f"{site_key}:again"]


def test_notification_for_an_unwalked_drive_bumps_no_generation(world, monkeypatch):
    handled = []

    async def record(connection_id, verified):
        handled.append((connection_id, [n["subscriptionId"] for n in verified]))

    monkeypatch.setattr("app.api.sharepoint_webhooks._process_verified_notifications", record)
    _mark_managed(world, "drive-managed")

    assert _notify(world, "sub-l").status_code == 202

    assert handled == [(world["conn_id"], ["sub-l"])]
    assert _kinds(world) == {"sp-delta": [], "sp-content-delta": [], "sp-membership-part": []}
    assert _requested_gen(world, "drive-legacy") == 0


def _received_decisions(world) -> list[tuple[str, list[str]]]:
    import json

    from src.repositories import audit_repo

    rows, _cursor = audit_repo().query(
        action="webhook.sharepoint_received", resource=f"source_connection:{world['conn_id']}", limit=10
    )
    params = [json.loads(r["params"]) if isinstance(r["params"], str) else r["params"] for r in rows]
    return [(p["decision"], p.get("drive_ids", [])) for p in params]


def _crawl_jobs(world) -> list[str]:
    from src.repositories import jobs_repo

    return [j["payload_json"]["connection_id"] for j in jobs_repo().list(kind="corpus-extraction")]


def test_notification_for_a_drive_without_a_first_load_queues_no_crawl_of_the_connection(world):
    _mark_managed(world, "drive-managed")

    assert _notify(world, "sub-l").status_code == 202

    assert _crawl_jobs(world) == []
    assert _received_decisions(world) == [("unmanaged_drive", ["drive-legacy"])]


def test_notification_naming_no_known_drive_still_reaches_the_crawl_path_of_a_walked_connection(world):
    _mark_managed(world, "drive-managed")

    assert _notify(world, "sub-unknown").status_code == 202

    assert _crawl_jobs(world) == [world["conn_id"]]
    assert all(decision != "unmanaged_drive" for decision, _drives in _received_decisions(world))


def test_a_failed_generation_dispatch_still_falls_back_to_the_crawl_path(world, monkeypatch):
    _mark_managed(world, "drive-managed")

    def fail(*_args, **_kwargs):
        raise RuntimeError("dispatch failed")

    monkeypatch.setattr("app.api.sharepoint_webhooks.dispatch_generation", fail)

    assert _notify(world, "sub-m").status_code == 202

    assert _crawl_jobs(world) == [world["conn_id"]]
    assert all(decision != "unmanaged_drive" for decision, _drives in _received_decisions(world))


def test_a_managed_drives_legacy_subscription_is_recreated_once_with_security(world):
    from connectors.sharepoint.subscriptions import ensure_subscriptions
    from src.repositories import source_connections_repo

    _mark_managed(world, "drive-managed")
    conn_id = world["conn_id"]

    def run():
        return asyncio.run(ensure_subscriptions(source_connections_repo().get(conn_id)))

    first = run()
    second = run()

    recorder = world["recorder"]
    assert (first["created"], first["unchanged"], second["unchanged"]) == (1, 1, 2)
    assert recorder.deletes == ["sub-m"]
    assert [c["resource"] for c in recorder.creates] == ["/drives/drive-managed/root"]
    assert recorder.create_prefer == ["includesecuritywebhooks"]
    records = {r["drive_id"]: r for r in _config(conn_id)["webhook_subscriptions"]}
    assert records["drive-managed"]["security"] is True
    assert "security" not in records["drive-legacy"]


def test_rotating_for_a_walked_connection_writes_the_vault_and_hides_the_secret(world):
    from connectors.sharepoint.webhook_secret import delete_webhook_secret

    client, token, conn_id = world["client"], world["token"], world["conn_id"]
    delete_webhook_secret(conn_id)

    unwalked = client.post(f"{ADMIN}/{conn_id}/webhook", headers=_auth(token))
    assert unwalked.status_code == 200 and "secret" in unwalked.json()
    assert _config(conn_id)["webhook_secret"] == unwalked.json()["secret"]

    _mark_managed(world, "drive-managed")
    walked = client.post(f"{ADMIN}/{conn_id}/webhook", headers=_auth(token))

    assert walked.status_code == 200
    assert walked.json()["has_secret"] is True and "secret" not in walked.json()
    assert not _config(conn_id).get("webhook_secret")
    status = client.get(f"{ADMIN}/{conn_id}/webhook/secret", headers=_auth(token)).json()
    assert status == {"has_secret": True, "in_vault": True}

    assert client.delete(f"{ADMIN}/{conn_id}/webhook/secret", headers=_auth(token)).status_code == 204
    assert client.get(f"{ADMIN}/{conn_id}/webhook/secret", headers=_auth(token)).json() == {
        "has_secret": False,
        "in_vault": False,
    }


def test_collection_mode_keeps_the_legacy_webhook_path_and_the_subscription_record(world):
    from connectors.sharepoint.subscriptions import ensure_subscriptions
    from src.repositories import source_connections_repo

    _set_read_model(world, "collection")
    _mark_managed(world, "drive-managed")
    handled = []

    async def record(connection_id, verified):
        handled.append([n["subscriptionId"] for n in verified])

    world["monkeypatch"].setattr("app.api.sharepoint_webhooks._process_verified_notifications", record)

    assert _notify(world, "sub-m").status_code == 202
    result = asyncio.run(ensure_subscriptions(source_connections_repo().get(world["conn_id"])))

    assert handled == [["sub-m"]]
    assert _kinds(world) == {"sp-delta": [], "sp-content-delta": [], "sp-membership-part": []}
    assert result["created"] == 0 and world["recorder"].creates == []
    records = _config(world["conn_id"])["webhook_subscriptions"]
    assert [r["subscription_id"] for r in records] == ["sub-m", "sub-l"]
    assert all("security" not in r for r in records)


def test_switching_to_document_recreates_with_security_and_moves_the_secret_then_rollback_drops_it(world):
    from app.worker.kinds_sharepoint_access import sync_webhook_plumbing
    from connectors.sharepoint.webhook_secret import delete_webhook_secret, has_vault_secret

    conn_id = world["conn_id"]
    _mark_managed(world, "drive-managed")
    delete_webhook_secret(conn_id)
    _patch_config(conn_id, {"webhook_secret": SECRET})
    _set_read_model(world, "collection")
    sync_webhook_plumbing([conn_id], document_mode=False)
    assert not has_vault_secret(conn_id) and world["recorder"].creates == []

    _set_read_model(world, "document")
    sync_webhook_plumbing([conn_id], document_mode=True)
    sync_webhook_plumbing([conn_id], document_mode=True)
    assert has_vault_secret(conn_id) and not _config(conn_id).get("webhook_secret")
    assert world["recorder"].create_prefer == ["includesecuritywebhooks"]
    assert {r["drive_id"]: r.get("security") for r in _config(conn_id)["webhook_subscriptions"]}[
        "drive-managed"
    ] is True

    _set_read_model(world, "collection")
    sync_webhook_plumbing([conn_id], document_mode=False)
    assert world["recorder"].create_prefer == ["includesecuritywebhooks", None]
    assert "security" not in {r["drive_id"]: r for r in _config(conn_id)["webhook_subscriptions"]}["drive-managed"]


def test_switching_to_document_creates_the_secret_and_subscriptions_of_a_connection_that_had_none(world):
    from app.worker.kinds_sharepoint_access import sync_webhook_plumbing
    from connectors.sharepoint.webhook_secret import delete_webhook_secret, has_vault_secret

    conn_id = world["conn_id"]
    _mark_managed(world, "drive-managed")
    delete_webhook_secret(conn_id)
    _forget_deletion(conn_id)
    _patch_config(conn_id, {"webhook_subscriptions": []})
    _set_read_model(world, "collection")
    sync_webhook_plumbing([conn_id], document_mode=False)
    assert not has_vault_secret(conn_id) and world["recorder"].creates == []

    _set_read_model(world, "document")
    sync_webhook_plumbing([conn_id], document_mode=True)
    sync_webhook_plumbing([conn_id], document_mode=True)
    assert has_vault_secret(conn_id)
    records = _config(conn_id)["webhook_subscriptions"]
    assert {r["drive_id"]: r.get("security") for r in records} == {"drive-managed": True, "drive-legacy": None}
    assert len(world["recorder"].creates) == 2


@pytest.mark.parametrize("walked", [False, True])
def test_a_deleted_webhook_secret_stays_deleted_until_a_new_one_is_rotated_in(world, walked):
    from app.worker.kinds_sharepoint_access import sync_webhook_plumbing
    from connectors.sharepoint.webhook_secret import (
        delete_webhook_secret,
        has_vault_secret,
        store_rotated_secret,
        webhook_secret,
    )

    conn_id = world["conn_id"]
    if walked:
        _mark_managed(world, "drive-managed")
    delete_webhook_secret(conn_id)
    _patch_config(conn_id, {"webhook_subscriptions": []})
    sync_webhook_plumbing([conn_id], document_mode=True)
    assert not has_vault_secret(conn_id) and world["recorder"].creates == []

    if not store_rotated_secret(conn_id, SECRET):
        _patch_config(conn_id, {"webhook_secret": SECRET})
    sync_webhook_plumbing([conn_id], document_mode=True)
    assert webhook_secret(conn_id) == SECRET and len(world["recorder"].creates) == 2


def test_rotating_after_a_rollback_to_collection_stays_in_the_vault(world):
    from connectors.sharepoint.webhook_secret import has_vault_secret, webhook_secret

    client, token, conn_id = world["client"], world["token"], world["conn_id"]
    _set_read_model(world, "collection")
    assert has_vault_secret(conn_id)

    rotated = client.post(f"{ADMIN}/{conn_id}/webhook", headers=_auth(token))

    assert rotated.status_code == 200 and "secret" not in rotated.json()
    assert webhook_secret(conn_id) not in (None, SECRET)
    assert not _config(conn_id).get("webhook_secret")


class _DirectoryGraph:
    def __init__(self, listed: list[dict]) -> None:
        self.listed = listed
        self.creates: list[dict] = []
        self.patches: list[str] = []
        self.deletes: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        import json

        path = request.url.path
        if request.method == "GET" and path == "/v1.0/subscriptions":
            return httpx.Response(200, json={"value": self.listed})
        if request.method == "POST" and path == "/v1.0/subscriptions":
            body = json.loads(request.content)
            self.creates.append(body)
            return httpx.Response(201, json={"id": f"dir-{len(self.creates)}", **body})
        if request.method == "PATCH":
            self.patches.append(path.rsplit("/", 1)[-1])
            return httpx.Response(200, json=json.loads(request.content))
        if request.method == "DELETE":
            self.deletes.append(path.rsplit("/", 1)[-1])
            return httpx.Response(204)
        raise AssertionError(f"unexpected Graph call: {request.method} {path}")


def _ensure_directory(world, graph: _DirectoryGraph) -> dict:
    from connectors.sharepoint.access.http import AccessHttp
    from connectors.sharepoint.directory_subscriptions import ensure_directory_subscriptions
    from connectors.sharepoint.settings import resolve_sharepoint_settings
    from src.repositories import source_connections_repo

    settings = resolve_sharepoint_settings(source_connections_repo().get(world["conn_id"]))

    async def run():
        async with AccessHttp(settings, transport=httpx.MockTransport(graph)) as http:
            return await ensure_directory_subscriptions(http, world["conn_id"], datetime.datetime.now(datetime.UTC))

    return asyncio.run(run())


def _directory_rows(world) -> dict:
    from src.repositories import sharepoint_directory_sync_repo

    return sharepoint_directory_sync_repo().rows(world["conn_id"])


def test_a_directory_notification_requests_a_read_before_202_and_never_a_corpus_extraction(world):
    from src.repositories import jobs_repo

    response = world["client"].post(
        f"{RECEIVER}/{world['conn_id']}",
        json={
            "value": [
                {"clientState": SECRET, "subscriptionId": "dir-g", "resource": "Groups/g1", "changeType": "updated"},
                {"clientState": "forged", "subscriptionId": "dir-u", "resource": "Users/u1", "changeType": "updated"},
            ]
        },
    )

    assert response.status_code == 202
    rows = _directory_rows(world)
    assert set(rows) == {"groups"}
    assert rows["groups"]["requested_gen"] > rows["groups"]["completed_gen"]
    assert rows["groups"]["oldest_unprocessed_at"] is not None
    assert [j["idempotency_key"] for j in jobs_repo().list(kind="sp-directory-delta")] == [
        f"sp-directory-delta:{world['conn_id']}"
    ]
    assert jobs_repo().list(kind="corpus-extraction") == []


def test_directory_subscriptions_are_created_once_and_orphans_go_without_touching_drive_subscriptions(world):
    from src.repositories import sharepoint_directory_sync_repo

    conn_id = world["conn_id"]
    url = f"{PUBLIC_ORIGIN}{RECEIVER}/{conn_id}"
    sharepoint_directory_sync_repo().request_reads(conn_id, datetime.datetime.now(datetime.UTC))
    graph = _DirectoryGraph(
        [
            {"id": "orphan-groups", "resource": "/groups", "notificationUrl": url},
            {"id": "sub-m", "resource": "drives/drive-managed/root", "notificationUrl": url},
            {"id": "other-instance", "resource": "/users", "notificationUrl": "https://other.example.com/x"},
        ]
    )

    first = _ensure_directory(world, graph)
    second = _ensure_directory(world, graph)

    assert first == {"groups": "created", "users": "created"}
    assert second == {"groups": "unchanged", "users": "unchanged"}
    assert graph.deletes == ["orphan-groups"]
    assert [(c["resource"], c["changeType"], c["lifecycleNotificationUrl"]) for c in graph.creates] == [
        ("/groups", "updated,deleted", url),
        ("/users", "updated,deleted", url),
    ]
    rows = _directory_rows(world)
    assert {r: rows[r]["subscription_id"] for r in rows} == {"groups": "dir-1", "users": "dir-2"}


def test_a_reauthorization_event_renews_and_a_rotated_secret_recreates(world):
    from connectors.sharepoint.webhook_secret import set_webhook_secret
    from src.repositories import sharepoint_directory_sync_repo

    conn_id = world["conn_id"]
    graph = _DirectoryGraph([])

    sharepoint_directory_sync_repo().request_reads(conn_id, datetime.datetime.now(datetime.UTC))
    _ensure_directory(world, graph)

    response = world["client"].post(
        f"{RECEIVER}/{conn_id}",
        json={
            "value": [{"clientState": SECRET, "subscriptionId": "dir-2", "lifecycleEvent": "reauthorizationRequired"}]
        },
    )
    assert response.status_code == 202
    assert _ensure_directory(world, graph) == {"groups": "unchanged", "users": "renewed"}
    assert graph.patches == ["dir-2"]

    set_webhook_secret(conn_id, "rotated-secret-0123456789abcdef")
    assert _ensure_directory(world, graph) == {"groups": "created", "users": "created"}
    assert sorted(graph.deletes) == ["dir-1", "dir-2"]


@pytest.mark.parametrize(
    ("read_model", "managed", "crawled"),
    [
        pytest.param("document", ["drive-managed", "drive-legacy"], False, id="document-all-drives-managed"),
        pytest.param("document", ["drive-managed"], True, id="document-one-drive-not-managed"),
        pytest.param("collection", ["drive-managed", "drive-legacy"], True, id="collection-model"),
    ],
)
def test_scheduled_sweep_crawls_a_due_connection_unless_the_delta_manages_every_drive(
    world, read_model, managed, crawled
):
    from src.repositories import jobs_repo

    world["monkeypatch"].setattr("app.api.admin_sharepoint._extraction_readiness", lambda: (True, None))
    world["monkeypatch"].setattr("app.api.admin_sharepoint._extraction_schedule_config", lambda: "every 1h")
    _set_read_model(world, read_model)
    for drive_id in managed:
        _mark_managed(world, drive_id)

    response = world["client"].post("/api/admin/sharepoint/extraction/run-due", headers=_auth(world["token"]))

    assert response.status_code == 200
    body = response.json()
    assert [j["payload_json"]["connection_id"] for j in jobs_repo().list(kind="corpus-extraction")] == (
        [world["conn_id"]] if crawled else []
    )
    assert body["dispatched"] == ([world["conn_id"]] if crawled else [])
    assert body["skipped_connections"] == (
        [] if crawled else [{"connection_id": world["conn_id"], "reason": "content_managed"}]
    )
    from app.api.admin_extraction import _crawl_schedule_next_run_at
    from src.repositories import source_connections_repo

    connection = source_connections_repo().get(world["conn_id"])
    next_run = _crawl_schedule_next_run_at(connection, now=datetime.datetime.now(datetime.UTC))
    assert (next_run is not None) == crawled
