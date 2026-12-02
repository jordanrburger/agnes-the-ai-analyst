from __future__ import annotations

import time
from datetime import date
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


@pytest.fixture
def open_counts_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "open_counts" else real(name))


@pytest.fixture
def fresh_access_window():
    import app.data_apps_subdomain as subdomain_mod

    subdomain_mod._seen.clear()
    yield subdomain_mod
    subdomain_mod._seen.clear()


def _opens(world, days: int = 30) -> dict:
    r = world.client.get(f"/api/data-apps/{SLUG}/usage", params={"days": days}, headers=world.owner)
    assert r.status_code == 200, r.text
    return r.json()


def _wait_for_opens(world, expected: int, paths: int | None = None) -> dict:
    deadline = time.monotonic() + 5
    while True:
        report = _opens(world)
        done = report["summary"]["opens"] == expected and (paths is None or len(report.get("paths", [])) == paths)
        if done or time.monotonic() > deadline:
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
                "INSERT INTO data_app_usage_days (app_id, day, user_id, opens, named_opens, last_opened_at, "
                "named_last_opened_at) VALUES (:a, :d, 'owner1', 4, 4, now(), now())"
            ),
            {"a": world.app_id, "d": (datetime.now(UTC) - timedelta(days=2)).date()},
        )
    report = _opens(world)
    assert report["summary"]["opens"] == 6
    assert report["summary"]["unique_viewers"] == 2
    assert sum(day["opens"] for day in report["daily"]) == 6


def test_a_day_mixing_named_and_unnamed_opens_names_only_the_named_one(world):
    from datetime import UTC, datetime

    import sqlalchemy as sa

    from src.repositories import data_app_usage_repo

    repo = data_app_usage_repo()
    repo.record_open(world.app_id, "owner1", named=True)
    with world.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE data_app_usage_days SET last_opened_at = last_opened_at - interval '20 minutes', "
                "named_last_opened_at = named_last_opened_at - interval '20 minutes' WHERE app_id = :a"
            ),
            {"a": world.app_id},
        )
        named_at = conn.execute(
            sa.text("SELECT named_last_opened_at FROM data_app_usage_days WHERE app_id = :a"), {"a": world.app_id}
        ).scalar()
    repo.record_open(world.app_id, "owner1", named=False)

    today = datetime.now(UTC).date()
    viewers = repo.viewers(world.app_id, since=today)
    assert [(v["user_id"], v["opens"], v["last_opened_at"]) for v in viewers] == [("owner1", 1, named_at)]
    assert repo.summary(world.app_id, since=today)["opens"] == 2
    assert repo.summary(world.app_id, since=today, every_open=False)["opens"] == 1
    assert repo.totals([world.app_id], every_open=False)[world.app_id]["opens"] == 1


def test_with_open_counts_on_an_untracked_app_counts_opens_without_naming_anyone(world, open_counts_on):
    assert world.client.get(f"/apps/{SLUG}/", headers={**world.owner, **DOCUMENT}).status_code == 200

    report = _wait_for_opens(world, 1)
    assert report["usage_tracking"] is False
    assert report["summary"]["opens"] == 1
    assert report["summary"]["unique_viewers"] == 1
    assert report["daily"][-1]["opens"] == 1
    assert report["viewers"] == []

    listed = world.client.get("/api/data-apps", headers=world.owner).json()
    assert [(a["opens_total"], a["opens_unique"]) for a in listed if a["slug"] == SLUG] == [(1, 1)]
    admin = world.client.get("/api/admin/data-apps/usage", headers=world.admin).json()
    assert [(a["opens_total"], a["opens_unique"]) for a in admin["apps"] if a["slug"] == SLUG] == [(1, 1)]


def test_a_signed_in_visit_under_apps_writes_one_access_row_per_window(world, fresh_access_window):
    from src.repositories import audit_repo

    def access_rows():
        rows, _ = audit_repo().query(action="data_app.access", limit=20)
        return [r for r in rows if r["user_id"] == "owner1" and r["resource"] == f"data_app:{SLUG}"]

    assert world.client.get(f"/apps/{SLUG}/", headers={**world.owner, **DOCUMENT}).status_code == 200
    assert world.client.get(f"/apps/{SLUG}/app.js", headers={**world.owner, **SCRIPT}).status_code == 200
    assert len(access_rows()) == 1

    fresh_access_window._seen[("owner1", SLUG)] = time.monotonic() - fresh_access_window._SEEN_TTL_S - 1
    assert world.client.get(f"/apps/{SLUG}/page", headers={**world.owner, **DOCUMENT}).status_code == 200
    assert len(access_rows()) == 2


def test_normalize_path_drops_query_fragment_and_ids():
    from src.data_apps.usage import normalize_path

    assert normalize_path("Tab-1/?x=1#top") == "/tab-1"
    assert normalize_path("orders/123/items/") == "/orders"
    assert normalize_path("123/items") == "/:id"
    assert normalize_path("") == "/"
    assert normalize_path("customers/john@acme.com") == "/customers"
    assert normalize_path("john@acme.com/orders") == "/:other"
    assert normalize_path("a%1b%0a/b\x00") == "/:other"
    assert normalize_path("/".join("abcdefgh")) == "/a"
    assert normalize_path("/a\n/b") == "/:other"


def test_sub_pages_are_counted_separately_while_the_switch_is_on(world, open_counts_on):
    world.client.patch(f"/api/data-apps/{SLUG}", json={"usage_tracking": True}, headers=world.owner)
    for page in ("tab-1", "tab-2", "tab-1?x=1"):
        assert world.client.get(f"/apps/{SLUG}/{page}", headers={**world.owner, **DOCUMENT}).status_code == 200

    report = _wait_for_opens(world, 1, paths=2)
    by_path = {entry["path"]: entry for entry in report["paths"]}
    assert set(by_path) == {"/tab-1", "/tab-2"}
    assert by_path["/tab-1"]["opens"] == 1
    assert by_path["/tab-1"]["unique_viewers"] == 1
    assert by_path["/tab-1"]["share"] == 1.0


def test_the_report_has_no_paths_while_the_switch_is_off(world, monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "open_counts" else real(name))
    world.client.patch(f"/api/data-apps/{SLUG}", json={"usage_tracking": True}, headers=world.owner)
    assert world.client.get(f"/apps/{SLUG}/tab-1", headers={**world.owner, **DOCUMENT}).status_code == 200
    assert "paths" not in _wait_for_opens(world, 1)


def test_a_full_app_replaces_its_least_opened_page(world):
    from src.repositories import data_app_usage_repo

    repo = data_app_usage_repo()
    for _ in range(2):
        repo.record_path_open(world.app_id, "owner1", "/p0", max_paths=2, window_s=0)
    repo.record_path_open(world.app_id, "owner1", "/p1", max_paths=2)
    repo.record_path_open(world.app_id, "owner1", "/p2", max_paths=2)
    paths = repo.paths(world.app_id, since=date(2000, 1, 1))
    assert sorted(p["path"] for p in paths) == ["/p0", "/p2"]


def test_a_page_counts_one_open_per_person_per_window(world):
    from src.repositories import data_app_usage_repo

    repo = data_app_usage_repo()
    repo.record_path_open(world.app_id, "owner1", "/w")
    repo.record_path_open(world.app_id, "owner1", "/w")
    assert repo.paths(world.app_id, since=date(2000, 1, 1))[0]["opens"] == 1
    repo.record_path_open(world.app_id, "owner1", "/w", window_s=0)
    assert repo.paths(world.app_id, since=date(2000, 1, 1))[0]["opens"] == 2


def test_rows_older_than_a_year_are_dropped_when_a_new_row_is_written(world):
    import sqlalchemy as sa

    from src.repositories import data_app_usage_repo

    with world.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO data_app_path_usage_days (app_id, day, user_id, path, opens, last_opened_at) "
                "VALUES (:app_id, (now() AT TIME ZONE 'UTC')::date - 400, 'owner1', '/old', 1, now())"
            ),
            {"app_id": world.app_id},
        )
    repo = data_app_usage_repo()
    repo.record_path_open(world.app_id, "owner1", "/new")
    paths = repo.paths(world.app_id, since=date(2000, 1, 1))
    assert [p["path"] for p in paths] == ["/new"]
