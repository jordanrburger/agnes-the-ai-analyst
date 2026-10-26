from __future__ import annotations

import time
from types import SimpleNamespace

import httpx
import pytest
import yaml

SLUG = "usage-app"
DOCUMENT = {"Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Accept": "text/html"}
SCRIPT = {"Sec-Fetch-Dest": "script", "Sec-Fetch-Mode": "no-cors", "Accept": "*/*"}


class _Body(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"hello from app"

    async def aclose(self) -> None:
        pass


def _upstream_client():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/plain"}, stream=_Body())

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine):
    import app.api.data_apps_proxy as proxy_api
    from app import instance_config
    from app.auth.jwt import create_access_token
    from app.coordination.factory import reset_coordination_for_tests
    from src.repositories import data_apps_repo, users_repo
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True, "allow_same_origin": True}}))
    instance_config._instance_config = None
    reset_coordination_for_tests()
    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
    repo = data_apps_repo()
    app_id = repo.create(slug=SLUG, name="Usage app", owner_user_id="owner1")
    repo.set_state(app_id, "running")
    monkeypatch.setattr(proxy_api, "_upstream_client", _upstream_client)
    return SimpleNamespace(
        client=client,
        engine=pg_engine,
        app_id=app_id,
        admin=_auth(admin_token),
        owner=_auth(create_access_token("owner1", "owner@test.com")),
        stranger=_auth(create_access_token("stranger1", "stranger@test.com")),
    )


def _opens(world, days: int = 30) -> dict:
    r = world.client.get(f"/api/data-apps/{SLUG}/usage", params={"days": days}, headers=world.owner)
    assert r.status_code == 200, r.text
    return r.json()


def _wait_for_opens(world, expected: int) -> dict:
    deadline = time.monotonic() + 5
    while True:
        report = _opens(world)
        if report["summary"]["opens"] == expected or time.monotonic() > deadline:
            return report
        time.sleep(0.05)


def test_an_open_is_counted_once_per_window_and_only_for_documents(world):
    patched = world.client.patch(f"/api/data-apps/{SLUG}", json={"usage_tracking": True}, headers=world.owner)
    assert patched.status_code == 200, patched.text
    assert patched.json()["usage_tracking"] is True

    assert world.client.get(f"/apps/{SLUG}/app.js", headers={**world.owner, **SCRIPT}).status_code == 200
    assert world.client.get(f"/apps/{SLUG}/", headers={**world.owner, **DOCUMENT}).status_code == 200
    assert world.client.get(f"/apps/{SLUG}/page", headers={**world.owner, **DOCUMENT}).status_code == 200

    report = _wait_for_opens(world, 1)
    assert report["summary"]["opens"] == 1
    assert report["summary"]["unique_viewers"] == 1
    assert report["summary"]["last_opened_at"] is not None
    assert len(report["daily"]) == 30
    assert report["daily"][-1]["opens"] == 1
    assert [v["email"] for v in report["viewers"]] == ["owner@test.com"]


def test_nothing_is_recorded_while_tracking_is_off_and_only_the_owner_reads_it(world, monkeypatch):
    from src.data_apps import usage

    attempts = []
    monkeypatch.setattr(usage, "record_open", lambda row, user_id: attempts.append(user_id))
    assert world.client.get(f"/apps/{SLUG}/", headers={**world.owner, **DOCUMENT}).status_code == 200
    assert attempts == []
    report = _opens(world)
    assert report["usage_tracking"] is False
    assert report["summary"]["opens"] == 0

    assert world.client.get(f"/api/data-apps/{SLUG}/usage", headers=world.stranger).status_code == 403
    refused = world.client.patch(f"/api/data-apps/{SLUG}", json={"usage_tracking": True}, headers=world.stranger)
    assert refused.status_code == 403


def test_a_new_hosted_app_follows_the_instance_tracking_default(world, monkeypatch):
    import sqlalchemy as sa

    from app import switches
    from src.repositories import data_apps_repo

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "data_app_usage_tracking_default" else real(name)
    )
    created = world.client.post("/api/data-apps", json={"slug": "tracked-app", "name": "Tracked"}, headers=world.admin)
    assert created.status_code == 201, created.text
    assert data_apps_repo().get_by_slug("tracked-app")["usage_tracking"] is True
    with world.engine.connect() as conn:
        params = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'data_app.create' AND resource = 'data_app:tracked-app'")
        ).scalar()
    assert params["usage_tracking"] is True


def test_unique_viewers_are_counted_per_person_across_days(world):
    from datetime import UTC, datetime, timedelta

    import sqlalchemy as sa

    from src.repositories import data_app_usage_repo

    repo = data_app_usage_repo()
    repo.record_open(world.app_id, "owner1")
    repo.record_open(world.app_id, "owner1")
    repo.record_open(world.app_id, "stranger1")
    with world.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO data_app_usage_days (app_id, day, user_id, opens, last_opened_at) "
                "VALUES (:a, :d, 'owner1', 4, now())"
            ),
            {"a": world.app_id, "d": (datetime.now(UTC) - timedelta(days=2)).date()},
        )
    report = _opens(world)
    assert report["summary"]["opens"] == 6
    assert report["summary"]["unique_viewers"] == 2
    assert sum(day["opens"] for day in report["daily"]) == 6
