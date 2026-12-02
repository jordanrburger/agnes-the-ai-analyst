from __future__ import annotations

import base64
import io
import os
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import yaml

SLUG = "sales"
BASE = "apps.example.com"
CODE = "ab" * 20
NEW_CODE = "de" * 20


def _write_config(state, config: dict) -> None:
    staged = state / "instance.yaml.tmp"
    staged.write_text(yaml.dump(config))
    os.replace(staged, state / "instance.yaml")


def _png(*, blank: bool = False) -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (1024, 768), "white")
    if not blank:
        ImageDraw.Draw(image).rectangle((0, 0, 512, 300), fill="navy")
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _result(
    *,
    accepted: bool = True,
    blank: bool = False,
    status: int = 200,
    failed: list[dict] | None = None,
    marker: str | None = None,
    server_error: bool | None = None,
) -> dict:
    item = {
        "http_status": status,
        "ready": True,
        "png_b64": base64.b64encode(_png(blank=blank)).decode(),
        "failed_requests": failed or [],
        "ready_marker": marker,
    }
    if server_error is not None:
        item["own_host_server_error"] = server_error
    result: dict = {"ok": True, "results": [item], "generation": 1}
    if accepted:
        result["accepted"] = {"cookies": 1, "ready_marker": True}
    return result


class _Store:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.modified: dict[str, datetime] = {}
        self.fail_puts = 0
        self.fail_lists = False
        self.on_last_modified = lambda key: None

    def put_bytes(self, key: str, data: bytes, md5: str) -> None:
        if self.fail_puts:
            self.fail_puts -= 1
            raise OSError("bucket unavailable")
        self.blobs[key] = data
        self.modified[key] = datetime.now(UTC)

    def get_bytes(self, key: str) -> bytes | None:
        return self.blobs.get(key)

    def delete_object(self, key: str) -> None:
        self.blobs.pop(key, None)

    def list_keys(self, prefix: str):
        if self.fail_lists:
            raise OSError("bucket did not answer")
        return [k for k in list(self.blobs) if k.startswith(prefix)]

    def last_modified(self, key: str) -> datetime | None:
        self.on_last_modified(key)
        return self.modified.get(key)


def _app(slug: str = SLUG, owner: str = "analyst1") -> str:
    from src.repositories import data_apps_repo

    repo = data_apps_repo()
    app_id = repo.create(slug=slug, name=slug.title(), owner_user_id=owner)
    repo.set_state(app_id, "running")
    repo.record_deploy(app_id, CODE)
    return app_id


def _begin(app_id: str, trigger: str = "manual", sha: str = CODE) -> str:
    from src.repositories import data_app_deployments_repo

    started = data_app_deployments_repo().begin(
        app_id=app_id,
        sha=sha,
        mode="prod",
        ref="main",
        trigger=trigger,
        triggered_by="",
        rollback_of=None,
        keep=20,
    )
    return str(started["id"])


def _deploy(app_id: str, trigger: str = "manual", sha: str = CODE) -> str:
    from app.api import data_apps
    from src.repositories import data_apps_repo

    deployment_id = _begin(app_id, trigger, sha)
    assert data_apps._finish_deployment(deployment_id, data_apps_repo().get(app_id), state="succeeded")
    return deployment_id


def _due(app_id: str) -> None:
    from src.repositories import data_app_screenshots_repo

    with data_app_screenshots_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE data_app_screenshots SET run_after = NULL WHERE app_id = :a"), {"a": app_id})


def _run() -> str:
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo

    row = data_app_screenshots_repo().claim(lease_s=300, max_attempts=app_screenshots.MAX_ATTEMPTS)
    assert row is not None
    return app_screenshots.process(row)


def _picture(app_id: str) -> dict | None:
    from src.repositories import data_app_screenshots_repo

    return data_app_screenshots_repo().pictures([app_id]).get(app_id)


def _wait_until(predicate, timeout: float = 30.0, why=lambda: "") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    pytest.fail(f"the workers did not get there in time {why()}")


def _workers_idle() -> bool:
    from app.render import app_screenshots, previews

    return not app_screenshots._drain_lock.locked() and not previews._drain_lock.locked()


def _old(store: _Store, *keys: str) -> None:
    for key in keys:
        store.modified[key] = datetime.now(UTC) - timedelta(hours=2)


def _audits(app_id: str) -> list[str]:
    from src.repositories import data_app_screenshots_repo

    with data_app_screenshots_repo().engine.connect() as conn:
        return [
            str(o)
            for o in conn.execute(
                sa.text(
                    "SELECT params->>'outcome' FROM audit_log WHERE action = 'data_app.screenshot' "
                    "AND user_id IS NULL AND params->>'app_id' = :a ORDER BY timestamp"
                ),
                {"a": app_id},
            ).scalars()
        ]


def _switch(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: on if name == "data_app_screenshots" else real(name))


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _listed(world, token: str) -> dict:
    response = world.client.get("/api/data-apps", headers=_auth(token))
    assert response.status_code == 200, response.text
    return next(a for a in response.json() if a["slug"] == SLUG)


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch, tmp_path):
    from app import instance_config
    from app.api import data_apps
    from app.coordination.factory import reset_coordination_for_tests
    from app.render import app_screenshots, browser_turn, previews, runner_client

    _write_config(
        tmp_path / "state",
        {"data_apps": {"enabled": True, "subdomain_base": BASE}, "render": {"previews": {"enabled": True}}},
    )
    instance_config._instance_config = None
    reset_coordination_for_tests()
    store = _Store()
    browser_turn._yielding.clear()
    real_kick = app_screenshots.kick
    monkeypatch.setattr(app_screenshots, "kick", lambda: None)
    monkeypatch.setattr(app_screenshots, "_store", lambda: store)
    legacy = _Store()
    monkeypatch.setattr(app_screenshots, "_legacy_store", lambda: legacy)
    monkeypatch.setattr(app_screenshots, "_runner_down_until", 0.0)
    monkeypatch.setattr(previews, "_runner_down_until", 0.0)
    monkeypatch.setattr(data_apps, "_capture_log_tail", lambda slug: "")
    world = SimpleNamespace(
        client=seeded_app_both["client"],
        backend=state_backend,
        store=store,
        legacy=legacy,
        specs=[],
        respond=lambda spec: _result(),
        owner=seeded_app_both["analyst_token"],
        admin=seeded_app_both["admin_token"],
        real_kick=real_kick,
        state=tmp_path / "state",
    )

    def preview_shot(spec: dict, *, timeout: float) -> dict:
        world.specs.append(spec)
        return world.respond(spec)

    monkeypatch.setattr(runner_client, "preview_shot", preview_shot)
    world.app_id = _app()
    yield world
    _wait_until(_workers_idle)
    if app_screenshots._timer is not None:
        app_screenshots._timer.cancel()
    browser_turn._yielding.clear()
    instance_config._instance_config = None
    reset_coordination_for_tests()


@pytest.fixture
def pg(world):
    if world.backend != "pg":
        pytest.skip("app screenshots are Postgres-only (A3 ratchet)")
    return world


def test_a_deployment_queues_a_picture_that_waits_for_the_app_to_run_and_then_shows_on_the_card(pg):
    from src.repositories import data_app_screenshots_repo, data_apps_repo

    repo = data_app_screenshots_repo()
    data_apps_repo().set_state(pg.app_id, "deploying")
    deployment_id = _deploy(pg.app_id, "code-save")
    assert repo.get(pg.app_id, deployment_id)["status"] == "queued"

    assert _run() == "released"
    waiting = repo.get(pg.app_id, deployment_id)
    assert (waiting["status"], waiting["attempts"]) == ("queued", 0)
    assert pg.specs == [] and _audits(pg.app_id) == []

    data_apps_repo().set_state(pg.app_id, "running")
    _due(pg.app_id)
    assert _run() == "rendered"

    spec = pg.specs[-1]
    assert spec["url"] == f"https://{SLUG}.{BASE}/" and spec["ready_marker"] is True
    assert spec["allow_hosts"] == [f"{SLUG}.{BASE}"] and spec["cookies"][0]["domain"] == f"{SLUG}.{BASE}"
    picture = _picture(pg.app_id)
    assert picture["deployment_id"] == deployment_id and picture["cover_key"] in pg.store.blobs
    assert _audits(pg.app_id) == ["rendered"]

    card = _listed(pg, pg.owner)
    assert card["cover_source"] == "rendered"
    assert card["cover_url"] == f"/api/data-apps/{SLUG}/screenshot?h={picture['cover_sha256'][:16]}"
    detail = pg.client.get(f"/api/data-apps/{SLUG}", headers=_auth(pg.owner)).json()
    assert (detail["cover_url"], detail["cover_source"]) == (card["cover_url"], "rendered")


def test_a_wake_redeploy_queues_nothing_and_the_sweep_does_not_reshoot_the_same_code(pg):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo

    repo = data_app_screenshots_repo()
    first = _deploy(pg.app_id)
    assert _run() == "rendered"

    woken = _deploy(pg.app_id, "wake-redeploy")

    assert repo.get(pg.app_id, woken) is None
    assert app_screenshots.sweep()["queued_backfill"] == 0
    assert _picture(pg.app_id)["deployment_id"] == first
    assert _listed(pg, pg.owner)["cover_source"] == "rendered"


def test_a_failed_store_keeps_the_old_picture_and_the_retry_stores_exactly_one_new_one(pg, monkeypatch):
    from src.repositories import data_app_screenshots_repo
    from src.repositories.data_app_screenshots_pg import DataAppScreenshotsPgRepository

    repo = data_app_screenshots_repo()
    _deploy(pg.app_id)
    assert _run() == "rendered"
    old = _picture(pg.app_id)

    newer = _deploy(pg.app_id)
    pg.store.fail_puts = 1
    assert _run() == "retry"
    assert repo.get(pg.app_id, newer)["outcome"] == "storage_failed"
    assert _picture(pg.app_id)["cover_key"] == old["cover_key"] and set(pg.store.blobs) == {old["cover_key"]}

    real = DataAppScreenshotsPgRepository.complete_in

    def broken(self, *args, **kwargs):
        raise sa.exc.OperationalError("UPDATE", {}, Exception("connection reset"))

    monkeypatch.setattr(DataAppScreenshotsPgRepository, "complete_in", broken)
    _due(pg.app_id)
    assert _run() == "retry"
    assert _picture(pg.app_id)["cover_key"] == old["cover_key"] and set(pg.store.blobs) == {old["cover_key"]}

    monkeypatch.setattr(DataAppScreenshotsPgRepository, "complete_in", real)
    _due(pg.app_id)
    assert _run() == "rendered"
    current = _picture(pg.app_id)
    assert current["deployment_id"] == newer and set(pg.store.blobs) == {current["cover_key"]}
    assert _audits(pg.app_id) == ["rendered", "rendered"]


def test_an_author_cover_uploaded_during_capture_wins_and_the_capture_is_discarded(pg):
    from src.repositories import data_app_files_repo, data_app_screenshots_repo

    deployment_id = _deploy(pg.app_id)

    def upload_during_capture(spec: dict) -> dict:
        data_app_files_repo().upsert(
            app_id=pg.app_id,
            path="_cover.png",
            content_type="image/png",
            size_bytes=10,
            sha256="0" * 64,
            uploaded_by="analyst1",
            max_files=100,
            max_total_bytes=10_000_000,
        )
        return _result()

    pg.respond = upload_during_capture
    assert _run() == "discarded_ineligible"

    assert data_app_screenshots_repo().get(pg.app_id, deployment_id)["status"] == "cancelled"
    assert pg.store.blobs == {} and _audits(pg.app_id) == ["discarded_ineligible"]
    card = _listed(pg, pg.owner)
    assert card["cover_source"] == "author" and card["cover_url"].endswith("/_cover.png")


def test_a_picture_stops_showing_when_the_app_changes_whose_data_it_reads(pg):
    from src.repositories import data_apps_repo

    _deploy(pg.app_id)

    def switch_to_viewer_during_capture(spec: dict) -> dict:
        data_apps_repo().set_data_identity(SLUG, "viewer")
        return _result()

    pg.respond = switch_to_viewer_during_capture
    assert _run() == "discarded_ineligible"
    assert pg.store.blobs == {}

    data_apps_repo().set_data_identity(SLUG, "owner")
    pg.respond = lambda spec: _result()
    _deploy(pg.app_id)
    assert _run() == "rendered"
    assert pg.client.get(f"/api/data-apps/{SLUG}/screenshot", headers=_auth(pg.owner)).status_code == 200

    data_apps_repo().transfer_owner(pg.app_id, "admin1")

    assert pg.client.get(f"/api/data-apps/{SLUG}/screenshot", headers=_auth(pg.admin)).status_code == 404
    card = _listed(pg, pg.admin)
    assert (card["cover_url"], card["cover_source"]) == (None, None)


def test_turning_the_switch_off_discards_a_running_capture_hides_pictures_and_on_again_requeues(pg, monkeypatch):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo, data_apps_repo

    repo = data_app_screenshots_repo()
    _deploy(pg.app_id)
    assert _run() == "rendered"
    url = f"/api/data-apps/{SLUG}/screenshot"

    data_apps_repo().record_deploy(pg.app_id, NEW_CODE)
    newer = _deploy(pg.app_id)

    def switch_off_during_capture(spec: dict) -> dict:
        _switch(monkeypatch, False)
        return _result()

    pg.respond = switch_off_during_capture
    assert _run() == "discarded_disabled"
    assert repo.get(pg.app_id, newer)["status"] == "cancelled"
    assert pg.client.get(url, headers=_auth(pg.owner)).status_code == 404
    assert _listed(pg, pg.owner)["cover_url"] is None
    assert app_screenshots.drain() == 0

    _switch(monkeypatch, True)
    assert pg.client.get(url, headers=_auth(pg.owner)).status_code == 404
    assert app_screenshots.sweep()["queued_backfill"] == 1
    assert repo.get(pg.app_id, newer)["status"] == "queued"


def test_an_old_runner_that_drops_the_grant_cookie_backs_off_without_using_an_attempt(pg):
    from app.render import app_screenshots, runner_client
    from src.repositories import data_app_screenshots_repo

    repo = data_app_screenshots_repo()
    deployment_id = _deploy(pg.app_id)
    pg.respond = lambda spec: _result(accepted=False)

    assert _run() == "released"
    assert repo.get(pg.app_id, deployment_id)["attempts"] == 0
    assert app_screenshots._runner_down()

    def refuses(spec: dict) -> dict:
        raise runner_client.RenderRunnerError("bad_preview_cookies")

    app_screenshots._runner_down_until = 0.0
    pg.respond = refuses
    _due(pg.app_id)
    assert _run() == "released"
    assert repo.get(pg.app_id, deployment_id)["attempts"] == 0
    assert pg.store.blobs == {} and _audits(pg.app_id) == []


def test_the_picture_is_served_privately_with_an_etag_to_people_who_may_open_the_app(pg):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    _deploy(pg.app_id)
    assert _run() == "rendered"
    url = f"/api/data-apps/{SLUG}/screenshot"

    served = pg.client.get(url, headers=_auth(pg.owner))

    assert served.status_code == 200 and served.headers["content-type"] == "image/jpeg"
    assert served.headers["cache-control"] == "private, no-cache"
    etag = served.headers["etag"]
    again = pg.client.get(url, headers={**_auth(pg.owner), "if-none-match": etag})
    assert again.status_code == 304 and again.content == b""
    users_repo().create(id="outsider1", email="outsider@test.com", name="Outsider")
    outsider = create_access_token("outsider1", "outsider@test.com")
    assert pg.client.get(url, headers=_auth(outsider)).status_code == 404
    assert pg.client.get(url).status_code == 401


def test_deleting_an_app_removes_its_pictures(pg):
    from app.api import data_apps
    from src.repositories import data_apps_repo

    _deploy(pg.app_id)
    assert _run() == "rendered"
    assert pg.store.blobs

    data_apps_repo().delete(pg.app_id)
    data_apps._purge_app_screenshots(pg.app_id)

    assert _picture(pg.app_id) is None and pg.store.blobs == {}


def test_on_duckdb_apps_have_no_picture_and_nothing_is_queued(world):
    from app.render import app_screenshots

    if world.backend != "duckdb":
        pytest.skip("the DuckDB backend path")

    card = _listed(world, world.owner)
    assert (card["cover_url"], card["cover_source"]) == (None, None)
    assert world.client.get(f"/api/data-apps/{SLUG}/screenshot", headers=_auth(world.owner)).status_code == 404
    assert app_screenshots.enqueue_deployment(world.app_id, "d1") is False
    assert app_screenshots.sweep() == {"skipped": "duckdb"}


def test_a_blank_first_attempt_is_tried_again_when_due_without_the_sweep(pg, monkeypatch):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo

    monkeypatch.setattr(app_screenshots, "kick", pg.real_kick)
    monkeypatch.setattr(app_screenshots, "RETRY_DELAYS_S", (1, 1))
    monkeypatch.setattr(app_screenshots, "RECHECK_MIN_S", 0)
    answers = iter([_result(blank=True), _result()])
    pg.respond = lambda spec: next(answers)

    deployment_id = _deploy(pg.app_id)

    _wait_until(lambda: (_picture(pg.app_id) or {}).get("deployment_id") == deployment_id)
    assert len(pg.specs) == 2
    assert data_app_screenshots_repo().get(pg.app_id, deployment_id)["attempts"] == 2


def test_a_kick_that_arrives_while_the_worker_is_finishing_is_not_lost(pg, monkeypatch):
    from app.render import app_screenshots

    monkeypatch.setattr(app_screenshots, "kick", pg.real_kick)
    other = _app("hr")
    real_schedule = app_screenshots._schedule_next
    late: list[str] = []

    def schedule_then_a_deployment_lands() -> None:
        real_schedule()
        if not late:
            late.append(_deploy(other))

    monkeypatch.setattr(app_screenshots, "_schedule_next", schedule_then_a_deployment_lands)

    _deploy(pg.app_id)

    _wait_until(lambda: bool(late) and (_picture(other) or {}).get("deployment_id") == late[0])
    assert len(pg.specs) == 2


def test_cancelling_and_queueing_a_deployment_again_never_opens_the_app_more_than_three_times(pg):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo, data_apps_repo

    repo = data_app_screenshots_repo()
    deployment_id = _deploy(pg.app_id)
    pg.respond = lambda spec: _result(blank=True)
    assert _run() == "retry"
    _due(pg.app_id)
    assert _run() == "retry"

    data_apps_repo().set_state(pg.app_id, "sleeping")
    _due(pg.app_id)
    assert _run() == "skipped_not_running"
    data_apps_repo().set_state(pg.app_id, "running")
    assert app_screenshots.sweep()["queued_backfill"] == 1
    assert repo.get(pg.app_id, deployment_id)["attempts"] == 2

    _due(pg.app_id)
    assert _run() == "failed"
    assert app_screenshots.sweep()["queued_backfill"] == 0
    assert not repo.enqueue(pg.app_id, deployment_id, "backfill", deployed_sha=CODE, deadline_s=900)
    assert len(pg.specs) == 3


def test_a_superseded_job_does_not_queue_the_wake_redeploy_that_replaced_it(pg):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo

    repo = data_app_screenshots_repo()
    _deploy(pg.app_id)
    woken = _deploy(pg.app_id, "wake-redeploy")

    assert _run() == "superseded"

    assert repo.get(pg.app_id, woken) is None
    assert pg.specs == []
    assert app_screenshots.sweep()["queued_backfill"] == 1
    assert repo.get(pg.app_id, woken)["reason"] == "backfill"


def test_a_deadline_expiry_is_audited_once_and_a_finish_that_changed_nothing_is_not(pg):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo

    repo = data_app_screenshots_repo()
    _deploy(pg.app_id)
    with repo.engine.begin() as conn:
        conn.execute(sa.text("UPDATE data_app_screenshots SET deadline_at = now() - interval '1 second'"))

    assert app_screenshots.drain() == 0
    assert app_screenshots.drain() == 0
    assert _audits(pg.app_id) == ["deadline_passed"]

    _deploy(pg.app_id)
    running = repo.claim(lease_s=300, max_attempts=app_screenshots.MAX_ATTEMPTS)
    _deploy(pg.app_id)
    assert _audits(pg.app_id) == ["deadline_passed", "superseded"]

    app_screenshots._finish(running, status="cancelled", outcome="skipped_not_running", slug=SLUG)
    assert _audits(pg.app_id) == ["deadline_passed", "superseded"]


def test_a_redirect_that_shows_a_page_is_not_kept_as_the_picture(pg):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo

    deployment_id = _deploy(pg.app_id)
    pg.respond = lambda spec: _result(status=302)

    assert _run() == "retry"

    assert data_app_screenshots_repo().get(pg.app_id, deployment_id)["outcome"] == "http_status"
    assert pg.store.blobs == {}
    assert app_screenshots.document_succeeded(_result(status=204))
    assert not app_screenshots.document_succeeded(_result(status=199))


def test_the_sweep_deletes_old_pictures_nothing_refers_to_and_keeps_the_rest(pg):
    from app.render import app_screenshots

    _deploy(pg.app_id)
    assert _run() == "rendered"
    live = _picture(pg.app_id)["cover_key"]
    gone_app = "data-app-screenshots/app-that-was-deleted/d1-l1.jpg"
    crashed = app_screenshots.screenshot_key(pg.app_id, "d0", "crashed")
    in_flight = app_screenshots.screenshot_key(pg.app_id, "d9", "inflight")
    for key in (gone_app, crashed, in_flight):
        pg.store.put_bytes(key, b"x", "")
    two_hours_ago = datetime.now(UTC) - timedelta(hours=2)
    for key in (gone_app, crashed, live):
        pg.store.modified[key] = two_hours_ago

    assert app_screenshots.sweep()["blobs_deleted"] == 2

    assert set(pg.store.blobs) == {live, in_flight}


def _artifact_not_yet_queued(world, monkeypatch) -> str:
    from app import instance_config, switches
    from tests.artifacts.fakes import FakeObjectStore

    _write_config(
        world.state,
        {
            "data_apps": {"enabled": True, "subdomain_base": BASE},
            "render": {"previews": {"enabled": True}},
            "artifacts": {"enabled": True, "host": "hub.agnes.example.com", "external_access": "allow"},
        },
    )
    instance_config._instance_config = None

    artifacts_store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: artifacts_store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    real_switch = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: False if name == "artifact_static_previews" else real_switch(name)
    )
    created = world.client.post(
        "/api/artifacts", json={"markdown": "# Plan\n\nOne.", "title": "Plan"}, headers=_auth(world.owner)
    )
    assert created.status_code == 201, created.text
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "artifact_static_previews" else real_switch(name)
    )
    return str(created.json()["id"])


def test_an_artifact_preview_queued_during_an_app_screenshot_runs_right_after_it(pg, monkeypatch):
    from app.render import app_screenshots, previews
    from src.repositories import artifact_previews_repo

    artifact_id = _artifact_not_yet_queued(pg, monkeypatch)
    monkeypatch.setattr(app_screenshots, "kick", pg.real_kick)
    other = _app("hr")
    order: list[str] = []
    queued: list[str] = []

    def respond(spec: dict) -> dict:
        order.append(spec["url"].split("/")[2].split(".")[0] if spec.get("cookies") else "artifact")
        if not queued:
            assert artifact_previews_repo().enqueue(artifact_id, 1, "new_version")
            previews.kick()
            _wait_until(lambda: not previews._drain_lock.locked())
            queued.append(_deploy(other))
        return _result()

    pg.respond = respond
    _deploy(pg.app_id)

    _wait_until(
        lambda: len(order) == 3 and _workers_idle(),
        why=lambda: f"runner saw {order}, preview row {artifact_previews_repo().get(artifact_id, 1)}",
    )
    assert order == [SLUG, "artifact", "hr"]
    assert artifact_previews_repo().get(artifact_id, 1)["status"] == "done"
    assert (_picture(other) or {}).get("deployment_id") == queued[0]


def test_a_runner_that_fails_after_the_request_reached_it_keeps_the_attempt(pg, monkeypatch):
    from app.render import app_screenshots, runner_client
    from src.repositories import data_app_screenshots_repo

    repo = data_app_screenshots_repo()
    deployment_id = _deploy(pg.app_id)

    def lost(spec: dict) -> dict:
        raise runner_client.RenderRunnerError("runner_unavailable")

    pg.respond = lost
    assert _run() == "retry"
    assert (repo.get(pg.app_id, deployment_id)["attempts"], repo.get(pg.app_id, deployment_id)["outcome"]) == (
        1,
        "runner_lost",
    )

    def unreachable(spec: dict) -> dict:
        raise runner_client.RenderRunnerError("runner_unavailable", sent=False)

    monkeypatch.setattr(app_screenshots, "_runner_down_until", 0.0)
    pg.respond = unreachable
    _due(pg.app_id)
    assert _run() == "released"
    assert repo.get(pg.app_id, deployment_id)["attempts"] == 1


def test_the_runner_client_says_whether_a_failed_request_reached_the_runner(monkeypatch):
    import httpx

    from app.render import runner_client

    def refused(*args, **kwargs):
        raise httpx.ConnectError("refused")

    def cut_off(*args, **kwargs):
        raise httpx.ReadTimeout("no answer")

    monkeypatch.setattr(httpx, "request", refused)
    with pytest.raises(runner_client.RenderRunnerError) as not_sent:
        runner_client.preview_shot({}, timeout=1)
    monkeypatch.setattr(httpx, "request", cut_off)
    with pytest.raises(runner_client.RenderRunnerError) as sent:
        runner_client.preview_shot({}, timeout=1)

    assert (not_sent.value.code, not_sent.value.sent) == ("runner_unavailable", False)
    assert (sent.value.code, sent.value.sent) == ("runner_unavailable", True)


def test_the_picture_sweep_reaches_orphans_beyond_its_first_page(pg, monkeypatch):
    from app.render import app_screenshots

    monkeypatch.setattr(app_screenshots, "RECONCILE_PAGE", 2)
    _deploy(pg.app_id)
    assert _run() == "rendered"
    live = _picture(pg.app_id)["cover_key"]
    orphans = [app_screenshots.screenshot_key(pg.app_id, f"d{n}", "gone") for n in range(5)]
    for key in orphans:
        pg.store.put_bytes(key, b"x", "")
    _old(pg.store, live, *orphans)

    for _ in range(3):
        app_screenshots.sweep()

    assert set(pg.store.blobs) == {live}


def test_the_picture_sweep_keeps_a_picture_whose_store_commits_while_it_looks(pg):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo

    key = app_screenshots.screenshot_key(pg.app_id, "d7", "late")
    pg.store.put_bytes(key, b"x", "")
    _old(pg.store, key)

    def the_store_commits(seen: str) -> None:
        if seen != key:
            return
        with data_app_screenshots_repo().engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_screenshots (app_id, deployment_id, status, reason, deadline_at, cover_key) "
                    "VALUES (:a, 'd7', 'done', 'deployed', now(), :k)"
                ),
                {"a": pg.app_id, "k": key},
            )

    pg.store.on_last_modified = the_store_commits

    assert app_screenshots.reconcile_blobs() == 0
    assert key in pg.store.blobs


def test_a_sweep_that_fails_halfway_still_audits_what_it_already_closed(pg, monkeypatch):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo
    from src.repositories.data_app_screenshots_pg import DataAppScreenshotsPgRepository

    _deploy(pg.app_id)
    with data_app_screenshots_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE data_app_screenshots SET status = 'running', attempts = 3, lease_token = 'gone', "
                "lease_until = now() - interval '1 second'"
            )
        )

    def broken(self):
        raise sa.exc.OperationalError("UPDATE", {}, Exception("connection reset"))

    monkeypatch.setattr(DataAppScreenshotsPgRepository, "fail_overdue", broken)

    with pytest.raises(sa.exc.OperationalError):
        app_screenshots.sweep()

    assert _audits(pg.app_id) == ["lease_expired"]


def test_idle_workers_do_not_wake_each_other_forever_while_another_job_holds_the_browser(pg, monkeypatch):
    from app.render import app_screenshots, previews
    from src.repositories import artifact_previews_repo, data_app_screenshots_repo

    artifact_id = _artifact_not_yet_queued(pg, monkeypatch)
    holder = _app("hr")
    with data_app_screenshots_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO data_app_screenshots "
                "(app_id, deployment_id, status, reason, attempts, deadline_at, lease_token, lease_until) "
                "VALUES (:a, 'elsewhere', 'running', 'deployed', 1, now() + interval '15 minutes', 'theirs', "
                "now() + interval '10 minutes')"
            ),
            {"a": holder},
        )
    assert artifact_previews_repo().enqueue(artifact_id, 1, "new_version")
    kicks = {"app": 0, "previews": 0}
    real_previews_kick = previews.kick

    def app_kick() -> None:
        kicks["app"] += 1
        pg.real_kick()

    def previews_kick() -> None:
        kicks["previews"] += 1
        real_previews_kick()

    monkeypatch.setattr(app_screenshots, "kick", app_kick)
    monkeypatch.setattr(previews, "kick", previews_kick)

    _deploy(pg.app_id)

    _wait_until(_workers_idle, timeout=10)
    assert kicks["app"] <= 2 and kicks["previews"] <= 1
    assert pg.specs == []
    assert artifact_previews_repo().get(artifact_id, 1)["status"] == "queued"


def test_a_worker_that_gets_a_handoff_with_nothing_left_to_do_still_wakes_the_one_that_yielded(pg, monkeypatch):
    from app.render import app_screenshots, browser_turn, previews
    from src.repositories import artifact_previews_repo

    artifact_id = _artifact_not_yet_queued(pg, monkeypatch)
    monkeypatch.setattr(app_screenshots, "kick", pg.real_kick)
    assert artifact_previews_repo().enqueue(artifact_id, 1, "new_version")
    browser_turn.hand_over(browser_turn.ARTIFACT_PREVIEWS, browser_turn.APP_SCREENSHOTS)
    previews.kick()
    _wait_until(lambda: not previews._drain_lock.locked())
    assert artifact_previews_repo().get(artifact_id, 1)["status"] == "queued"

    app_screenshots.kick()

    _wait_until(lambda: artifact_previews_repo().get(artifact_id, 1)["status"] == "done" and _workers_idle())
    assert [spec for spec in pg.specs if spec.get("cookies")] == []


def test_clearing_an_expired_handoff_still_counts_as_releasing_it():
    from app.render import browser_turn

    browser_turn._yielding.clear()
    browser_turn.hand_over(browser_turn.ARTIFACT_PREVIEWS, browser_turn.APP_SCREENSHOTS)
    browser_turn._yielding[browser_turn.ARTIFACT_PREVIEWS] = 0.0

    assert browser_turn.take_back(browser_turn.ARTIFACT_PREVIEWS) is True
    assert browser_turn.take_back(browser_turn.ARTIFACT_PREVIEWS) is False


def test_a_first_screen_whose_own_data_request_failed_keeps_the_previous_picture(pg):
    from src.repositories import data_app_screenshots_repo

    _deploy(pg.app_id)
    assert _run() == "rendered"
    good = _picture(pg.app_id)
    newer = _deploy(pg.app_id)
    pg.respond = lambda spec: _result(failed=[{"url": f"https://{SLUG}.{BASE}/api/data", "status": 502}])

    assert _run() == "retry"

    assert data_app_screenshots_repo().get(pg.app_id, newer)["outcome"] == "app_request_failed"
    assert _picture(pg.app_id)["cover_key"] == good["cover_key"]

    pg.respond = lambda spec: _result(
        failed=[
            {"url": f"https://{SLUG}.{BASE}/favicon.ico", "status": 404},
            {"url": "https://cdn.example.net/lib.js", "status": 503},
            {"url": f"https://{SLUG}.{BASE}/socket", "error": "net::ERR_ABORTED"},
        ]
    )
    _due(pg.app_id)
    assert _run() == "rendered"
    assert _picture(pg.app_id)["deployment_id"] == newer


def test_the_sweep_takes_a_first_picture_of_an_app_that_only_woke_up_and_not_a_second_of_the_same_code(pg):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo

    woken = _deploy(pg.app_id, "wake-redeploy")
    assert data_app_screenshots_repo().get(pg.app_id, woken) is None

    assert app_screenshots.sweep()["queued_backfill"] == 1
    assert _run() == "rendered"
    assert _picture(pg.app_id)["deployment_id"] == woken

    again = _deploy(pg.app_id, "wake-redeploy")
    assert app_screenshots.sweep()["queued_backfill"] == 0
    assert data_app_screenshots_repo().get(pg.app_id, again) is None


def test_the_sweep_stops_queueing_code_whose_three_openings_are_spent(pg):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo

    woken = _deploy(pg.app_id, "wake-redeploy")
    with data_app_screenshots_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO data_app_screenshots "
                "(app_id, deployment_id, status, reason, deployed_sha, attempts, deadline_at) "
                "VALUES (:a, :d, 'failed', 'backfill', :sha, 3, now())"
            ),
            {"a": pg.app_id, "d": woken, "sha": CODE},
        )
    _deploy(pg.app_id, "wake-redeploy")

    assert app_screenshots.sweep()["queued_backfill"] == 0


def test_a_picture_of_older_code_stops_showing_once_new_code_is_deployed_but_survives_a_wake(pg):
    from src.repositories import data_apps_repo

    _deploy(pg.app_id)
    assert _run() == "rendered"
    url = f"/api/data-apps/{SLUG}/screenshot"

    _deploy(pg.app_id, "wake-redeploy")
    assert pg.client.get(url, headers=_auth(pg.owner)).status_code == 200
    assert _listed(pg, pg.owner)["cover_source"] == "rendered"

    data_apps_repo().record_deploy(pg.app_id, NEW_CODE)

    assert pg.client.get(url, headers=_auth(pg.owner)).status_code == 404
    card = _listed(pg, pg.owner)
    assert (card["cover_url"], card["cover_source"]) == (None, None)


def test_a_drawn_screen_is_kept_despite_client_errors_or_a_server_error_the_app_marked_ready_over(pg):
    from src.repositories import data_app_screenshots_repo

    _deploy(pg.app_id)
    own = f"https://{SLUG}.{BASE}"
    pg.respond = lambda spec: _result(
        failed=[{"url": f"{own}/analytics", "status": 429}, {"url": f"{own}/api/session", "status": 401}]
    )
    assert _run() == "rendered"

    newer = _deploy(pg.app_id)
    pg.respond = lambda spec: _result(
        failed=[{"url": f"{own}/api/extra", "status": 502}], marker="seen", server_error=True
    )
    assert _run() == "rendered"
    assert _picture(pg.app_id)["deployment_id"] == newer

    latest = _deploy(pg.app_id)
    pg.respond = lambda spec: _result(failed=[{"url": f"{own}/api/data", "status": 502}], marker="absent")
    assert _run() == "retry"
    assert data_app_screenshots_repo().get(pg.app_id, latest)["outcome"] == "app_request_failed"


def test_a_server_error_past_the_kept_diagnostics_still_fails_the_capture(pg):
    from src.repositories import data_app_screenshots_repo

    deployment_id = _deploy(pg.app_id)
    noise = [{"url": f"https://{SLUG}.{BASE}/asset{n}.png", "status": 404} for n in range(50)]
    pg.respond = lambda spec: _result(failed=noise, marker="absent", server_error=True)

    assert _run() == "retry"
    assert data_app_screenshots_repo().get(pg.app_id, deployment_id)["outcome"] == "app_request_failed"


def test_app_screenshots_are_stored_in_the_artifacts_object_store(monkeypatch):
    from app.render import app_screenshots
    from src.artifacts.store import ArtifactsStoreUnavailable
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    assert app_screenshots._store() is store
    assert app_screenshots._store_blocked() is None

    def missing():
        raise ArtifactsStoreUnavailable("artifacts.object_store.bucket is not configured")

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", missing)
    assert app_screenshots._store_blocked() == "object_store_not_configured"

    def broken():
        raise ArtifactsStoreUnavailable("artifacts.object_store.backend 'ftp' is not supported")

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", broken)
    assert app_screenshots._store_blocked() == "object_store_invalid"


def test_a_broken_or_silent_artifacts_store_never_opens_the_app_and_old_pictures_stay_readable(monkeypatch):
    from app.render import app_screenshots
    from src.data_apps import files_store
    from tests.artifacts.fakes import FakeObjectStore

    def unbuildable():
        raise ValueError("Invalid endpoint: not-a-url")

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", unbuildable)
    assert app_screenshots._store_blocked() == "object_store_invalid"

    class Silent(FakeObjectStore):
        def list_keys(self, prefix):
            raise PermissionError("no credentials")

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: Silent())
    assert app_screenshots._store_blocked() is None
    assert app_screenshots._store_blocked(probe=True) == "object_store_unreachable"

    current, legacy = FakeObjectStore(), FakeObjectStore()
    old_key = app_screenshots.screenshot_key("app1", "d1", "lease")
    legacy.put_bytes(old_key, b"old", "")
    current.put_bytes(app_screenshots.screenshot_key("app1", "d2", "lease"), b"new", "")
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: current)
    monkeypatch.setattr(files_store, "files_object_store", lambda: legacy)

    assert app_screenshots.read_picture(old_key) == b"old"
    assert app_screenshots.purge_app("app1") == 2
    assert not current.objects and not legacy.objects


def test_a_picture_is_read_from_the_files_store_whenever_the_artifacts_store_cannot_answer(monkeypatch):
    from app.render import app_screenshots
    from src.artifacts.store import ArtifactsStoreUnavailable
    from src.data_apps import files_store
    from tests.artifacts.fakes import FakeObjectStore

    key = app_screenshots.screenshot_key("app1", "d1", "lease")
    legacy = FakeObjectStore()
    legacy.put_bytes(key, b"old", "")
    monkeypatch.setattr(files_store, "files_object_store", lambda: legacy)

    def unconfigured():
        raise ArtifactsStoreUnavailable("artifacts.object_store is not configured")

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", unconfigured)
    assert app_screenshots.read_picture(key) == b"old"

    class Failing(FakeObjectStore):
        def get_bytes(self, key):
            raise OSError("bucket did not answer")

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: Failing())
    assert app_screenshots.read_picture(key) == b"old"

    class Broken(FakeObjectStore):
        def get_bytes(self, key):
            raise OSError("disk gone")

    monkeypatch.setattr(files_store, "files_object_store", lambda: Broken())
    assert app_screenshots.read_picture(key) is None


def test_a_replaced_picture_is_deleted_from_both_stores(pg):
    _deploy(pg.app_id)
    assert _run() == "rendered"
    old = _picture(pg.app_id)["cover_key"]
    pg.legacy.put_bytes(old, pg.store.blobs[old], "")

    _deploy(pg.app_id)
    assert _run() == "rendered"

    assert old not in pg.store.blobs and old not in pg.legacy.blobs
    assert _picture(pg.app_id)["cover_key"] in pg.store.blobs


def test_a_store_that_does_not_answer_holds_the_job_without_opening_the_app(pg):
    from src.repositories import data_app_screenshots_repo

    repo = data_app_screenshots_repo()
    deployment_id = _deploy(pg.app_id)
    pg.store.fail_lists = True

    assert _run() == "released"

    row = repo.get(pg.app_id, deployment_id)
    assert (row["status"], row["attempts"]) == ("queued", 0)
    assert pg.specs == []

    pg.store.fail_lists = False
    _due(pg.app_id)
    assert _run() == "rendered"
    assert len(pg.specs) == 1


def test_a_job_that_waited_out_its_deadline_on_the_store_is_queued_again_once_the_store_answers(pg):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo

    repo = data_app_screenshots_repo()
    deployment_id = _deploy(pg.app_id)
    pg.store.fail_lists = True
    assert _run() == "released"
    with repo.engine.begin() as conn:
        conn.execute(sa.text("UPDATE data_app_screenshots SET deadline_at = now() - interval '1 second'"))
    assert app_screenshots.drain() == 0
    failed = repo.get(pg.app_id, deployment_id)
    assert (failed["status"], failed["attempts"]) == ("failed", 0)

    pg.store.fail_lists = False

    assert app_screenshots.sweep()["queued_backfill"] == 0
    assert repo.get(pg.app_id, deployment_id)["status"] == "failed"

    with repo.engine.begin() as conn:
        conn.execute(sa.text("UPDATE data_app_screenshots SET finished_at = now() - interval '61 minutes'"))

    assert app_screenshots.sweep()["queued_backfill"] == 1
    assert repo.get(pg.app_id, deployment_id)["status"] == "queued"
    assert _run() == "rendered"
