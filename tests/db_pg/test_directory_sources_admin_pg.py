from __future__ import annotations

import pytest

from ._hr_util import PERSONIO_HOST, WORKDAY_HOST, hr_reset, hr_world_fixture  # noqa: F401

pytestmark = pytest.mark.pg_only

SOURCES = "/api/admin/directory/sources"
PUBLIC = "https://agnes.lumen-labs.example"


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine, hr_reset):  # noqa: F811
    world, _ = hr_world_fixture(tmp_path, monkeypatch, pg_engine, {}, {}, public_url=PUBLIC)
    world.public_url = PUBLIC
    return world


def _admin(world, method: str, path: str, **kwargs):
    return world.client.request(method, path, headers={"Authorization": f"Bearer {world.token}"}, **kwargs)


def _workday(world, name: str = "workday"):
    created = _admin(
        world,
        "POST",
        SOURCES,
        json={
            "name": name,
            "kind": "hris:workday",
            "base_url": WORKDAY_HOST,
            "tenant": "lumen",
            "username": "isu@lumen",
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


def test_adding_a_source_validates_the_settings_and_never_returns_a_secret(world):
    assert (
        _admin(world, "POST", SOURCES, json={"name": "workday", "kind": "hris:workday"}).json()["detail"]["field"]
        == "base_url"
    )
    plain_http = _admin(
        world,
        "POST",
        SOURCES,
        json={
            "name": "workday",
            "kind": "hris:workday",
            "base_url": "http://x.example",
            "tenant": "t",
            "username": "u@t",
        },
    )
    assert plain_http.status_code == 422 and plain_http.json()["detail"]["field"] == "base_url"
    assert _admin(world, "POST", SOURCES, json={"name": "admin", "kind": "scim"}).status_code == 422

    created = _workday(world)
    assert created["secret_set"] is False and created["kind"] == "hris:workday" and created["rank"] == 1
    assert _admin(world, "POST", SOURCES, json={"name": "workday", "kind": "scim"}).status_code == 409
    stored = _admin(world, "PUT", f"{SOURCES}/workday/secret", json={"secret": "isu-password"})
    assert stored.status_code == 200 and stored.json() == {"name": "workday", "secret_set": True}
    shown = _admin(world, "GET", f"{SOURCES}/workday")
    assert shown.json()["secret_set"] is True and "isu-password" not in shown.text
    assert "isu-password" not in _admin(world, "GET", SOURCES).text

    changed = _admin(world, "PATCH", f"{SOURCES}/workday", json={"interval_minutes": 120, "show_future_hires": True})
    assert changed.status_code == 200
    assert _admin(world, "GET", f"{SOURCES}/workday").json()["interval_minutes"] == 120
    assert (
        _admin(world, "PATCH", f"{SOURCES}/workday", json={"interval_minutes": 120, "base_url": "ftp://x"}).status_code
        == 422
    )
    kinds = [r["action"] for r in world.rows("SELECT action FROM audit_log")]
    assert "directory.source_add" in kinds and "directory.source_secret" in kinds and "directory.source_rank" in kinds


def test_test_shows_five_people_or_the_vendors_error_and_sweep_reads_everyone(world):
    _workday(world)
    _admin(world, "PUT", f"{SOURCES}/workday/secret", json={"secret": "isu-password"})
    tried = _admin(world, "POST", f"{SOURCES}/workday/test")
    assert tried.status_code == 200
    body = tried.json()
    assert body["ok"] is True and len(body["people"]) == 5 and body["people"][0]["status"] == "active"
    assert world.scalar("SELECT count(*) FROM directory_source_rows") == 0

    world.mock.scenario("bad_permission", vendor="workday")
    denied = _admin(world, "POST", f"{SOURCES}/workday/test").json()
    assert denied["ok"] is False
    assert denied["error"]["message"] == "Processing error occurred. The task submitted is not authorized."
    assert denied["error"]["code"] == "permission_missing"

    world.mock.reset()
    swept = _admin(world, "POST", f"{SOURCES}/workday/sweep")
    assert swept.status_code == 200 and swept.json()["read"] == 65 and swept.json()["failed"] == 0
    listed = {s["source"]: s for s in _admin(world, "GET", SOURCES).json()["sources"]}
    assert listed["workday"]["kind"] == "hris:workday" and listed["workday"]["row_count"] == 65
    audit = [r["action"] for r in world.rows("SELECT action FROM audit_log")]
    assert audit.count("directory.source_test") == 2 and audit.count("directory.sweep") >= 2

    removed = _admin(world, "DELETE", f"{SOURCES}/workday")
    assert removed.status_code == 200 and removed.json()["removed_count"] == 65 and removed.json()["plan_id"] is None
    assert _admin(world, "GET", f"{SOURCES}/workday").status_code == 404
    assert world.scalar("SELECT count(*) FROM user_org_attributes") == 0
    from src.repositories import system_secrets_repo

    assert system_secrets_repo().has("directory-workday-secret") is False


def test_a_personio_webhook_is_registered_pinged_and_removed_and_a_scim_source_cannot_be_swept(world):
    created = _admin(
        world,
        "POST",
        SOURCES,
        json={"name": "personio", "kind": "hris:personio", "base_url": PERSONIO_HOST, "client_id": "c1", "secret": "s"},
    )
    assert (
        created.status_code == 201 and created.json()["secret_set"] is True and created.json()["delivery"] == "webhook"
    )
    deliveries: list[int] = []

    def sender(url, headers, body):
        response = world.client.post("/api/directory/sources/personio/webhook", content=body, headers=headers)
        deliveries.append(response.status_code)
        return response.status_code

    world.mock.webhooks.sender = sender
    registered = _admin(world, "POST", f"{SOURCES}/personio/webhook")
    assert registered.status_code == 201, registered.text
    result = registered.json()
    assert result["url"] == f"{PUBLIC}/api/directory/sources/personio/webhook"
    assert result["is_delivered"] is True and result["status_code"] == 202
    (subscription,) = world.mock.webhooks.subscriptions.values()
    assert subscription["status"] == "ENABLED" and len(subscription["enabled_events"]) == 8
    shown = _admin(world, "GET", f"{SOURCES}/personio").json()
    assert shown["webhook_id"] == result["webhook_id"] and shown["webhook_secret_set"] is True
    assert shown["events_24h"]["accepted"] == 1
    assert _admin(world, "POST", f"{SOURCES}/personio/webhook").status_code == 409

    gone = _admin(world, "DELETE", f"{SOURCES}/personio/webhook")
    assert gone.status_code == 204
    assert world.mock.webhooks.subscriptions == {}
    late = world.client.post(
        "/api/directory/sources/personio/webhook",
        content=b"{}",
        headers={"X-Personio-Webhook-Timestamp": "x", "X-Personio-Webhook-Signature": "y"},
    )
    assert late.status_code == 401

    world.mock.scenario("pe_webhook_private_url")
    denied = _admin(world, "POST", f"{SOURCES}/personio/webhook")
    assert denied.status_code == 422 and denied.json()["detail"]["error"] == "webhook_unreachable"

    assert _admin(world, "POST", SOURCES, json={"name": "idp-scim", "kind": "scim"}).status_code == 201
    assert _admin(world, "POST", f"{SOURCES}/idp-scim/sweep").status_code == 404
    token = _admin(world, "POST", f"{SOURCES}/idp-scim/scim-token", json={}).json()
    assert token["scim_endpoint"].endswith("/scim/v2") and token["token"]
    assert _admin(world, "POST", f"{SOURCES}/workday/scim-token", json={}).status_code == 404


def test_a_registered_webhook_is_adopted_rotated_pinged_and_redelivered(world):
    from datetime import UTC, datetime, timedelta

    from src.repositories import system_secrets_repo

    _admin(
        world,
        "POST",
        SOURCES,
        json={"name": "personio", "kind": "hris:personio", "base_url": PERSONIO_HOST, "client_id": "c1", "secret": "s"},
    )

    def sender(url, headers, body):
        return world.client.post("/api/directory/sources/personio/webhook", content=body, headers=headers).status_code

    world.mock.webhooks.sender = sender
    url = f"{PUBLIC}/api/directory/sources/personio/webhook"
    status, _, body = world.mock.handle(
        "personio", "POST", "/v2/auth/token", {}, {}, b"grant_type=client_credentials&client_id=c&client_secret=s"
    )
    import json

    token = json.loads(body)["access_token"]
    world.mock.handle(
        "personio",
        "POST",
        "/v2/webhooks",
        {},
        {"authorization": f"Bearer {token}"},
        json.dumps({"url": url, "enabled_events": ["ping"]}).encode(),
    )
    adopted = _admin(world, "POST", f"{SOURCES}/personio/webhook")
    assert adopted.status_code == 201, adopted.text
    (subscription,) = world.mock.webhooks.subscriptions.values()
    assert subscription["status"] == "ENABLED" and len(subscription["enabled_events"]) == 8
    vault = system_secrets_repo()
    assert vault.get("directory-personio-webhook-secret") == subscription["active"]["value"]
    assert adopted.json()["is_delivered"] is True

    before = vault.get("directory-personio-webhook-secret")
    rotated = _admin(world, "POST", f"{SOURCES}/personio/webhook/rotate")
    assert rotated.status_code == 200
    after = vault.get("directory-personio-webhook-secret")
    assert after != before and after == subscription["active"]["value"]
    world.mock.scenario("pe_webhook_rotation")
    assert world.rows("SELECT count(*) AS n FROM directory_source_events")[0]["n"] >= 1

    pinged = _admin(world, "POST", f"{SOURCES}/personio/webhook/ping")
    assert pinged.status_code == 200 and pinged.json()["is_delivered"] is True
    assert _admin(world, "GET", f"{SOURCES}/personio").json()["last_ping_at"] is not None

    since = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    resent = _admin(world, "POST", f"{SOURCES}/personio/webhook/redeliver", json={"since": since})
    assert resent.status_code == 200 and resent.json()["total"] >= 1
    duplicates = world.rows("SELECT COALESCE(sum(duplicate_count), 0) AS n FROM directory_source_events")[0]["n"]
    assert duplicates >= 1
    too_old = (datetime.now(UTC) - timedelta(days=45)).isoformat()
    assert _admin(world, "POST", f"{SOURCES}/personio/webhook/redeliver", json={"since": too_old}).status_code == 422
    actions = [r["action"] for r in world.rows("SELECT action FROM audit_log")]
    assert "directory.webhook_rotate" in actions and "directory.webhook_redeliver" in actions


def test_every_source_route_refuses_while_the_people_switch_is_off_even_with_the_directory_on(world):
    import yaml

    from app import instance_config

    _workday(world)
    (world.tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump({"features": {"people": False, "directory": True}})
    )
    instance_config._instance_config = None
    named = f"{SOURCES}/workday"
    calls = (
        ("POST", SOURCES, {"name": "other", "kind": "scim"}),
        ("GET", named, None),
        ("PUT", f"{named}/secret", {"secret": "x"}),
        ("POST", f"{named}/test", None),
        ("POST", f"{named}/sweep", None),
        ("POST", f"{named}/scim-token", {}),
        ("POST", f"{named}/webhook", {}),
        ("DELETE", f"{named}/webhook", None),
        ("POST", f"{named}/webhook/rotate", None),
        ("POST", f"{named}/webhook/ping", None),
        ("POST", f"{named}/webhook/redeliver", {}),
        ("PATCH", named, {"interval_minutes": 120}),
    )
    seen = [
        (method, path, r.status_code, r.json()["detail"]["error"])
        for method, path, body in calls
        for r in [_admin(world, method, path, **({"json": body} if body is not None else {}))]
    ]
    assert [(m, p, c, e) for m, p, c, e in seen if (c, e) != (409, "people_disabled")] == []
    assert world.scalar("SELECT count(*) FROM org_sources WHERE source = 'other'") == 0
