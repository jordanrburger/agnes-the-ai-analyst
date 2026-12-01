from __future__ import annotations

import base64
import io
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import yaml

SLUG = "sales"
BASE = "apps.example.com"


def _png(*, blank: bool = False) -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (1024, 768), "white")
    if not blank:
        ImageDraw.Draw(image).rectangle((0, 0, 512, 300), fill="navy")
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _result(*, accepted: bool = True, blank: bool = False, status: int = 200) -> dict:
    item = {
        "http_status": status,
        "ready": True,
        "png_b64": base64.b64encode(_png(blank=blank)).decode(),
        "failed_requests": [],
    }
    result: dict = {"ok": True, "results": [item], "generation": 1}
    if accepted:
        result["accepted"] = {"cookies": 1, "ready_marker": True}
    return result


class _Store:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.modified: dict[str, datetime] = {}
        self.fail_puts = 0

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
        return [k for k in list(self.blobs) if k.startswith(prefix)]

    def last_modified(self, key: str) -> datetime | None:
        return self.modified.get(key)


def _app(slug: str = SLUG, owner: str = "analyst1") -> str:
    from src.repositories import data_apps_repo

    repo = data_apps_repo()
    app_id = repo.create(slug=slug, name=slug.title(), owner_user_id=owner)
    repo.set_state(app_id, "running")
    repo.record_deploy(app_id, "abc123")
    return app_id


def _begin(app_id: str, trigger: str = "manual") -> str:
    from src.repositories import data_app_deployments_repo

    started = data_app_deployments_repo().begin(
        app_id=app_id,
        sha="abc123",
        mode="prod",
        ref="main",
        trigger=trigger,
        triggered_by="",
        rollback_of=None,
        keep=20,
    )
    return str(started["id"])


def _deploy(app_id: str, trigger: str = "manual") -> str:
    from app.api import data_apps
    from src.repositories import data_apps_repo

    deployment_id = _begin(app_id, trigger)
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


def _drain_once() -> None:
    from app.render import app_screenshots

    assert app_screenshots._drain_lock.acquire(blocking=False)
    app_screenshots._again.set()
    app_screenshots._drain_then_release()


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
    from app.render import app_screenshots, runner_client

    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump({"data_apps": {"enabled": True, "subdomain_base": BASE}})
    )
    instance_config._instance_config = None
    reset_coordination_for_tests()
    store = _Store()
    monkeypatch.setattr(app_screenshots, "kick", lambda: None)
    monkeypatch.setattr(app_screenshots, "_store", lambda: store)
    monkeypatch.setattr(app_screenshots, "_runner_down_until", 0.0)
    monkeypatch.setattr(data_apps, "_capture_log_tail", lambda slug: "")
    world = SimpleNamespace(
        client=seeded_app_both["client"],
        backend=state_backend,
        store=store,
        specs=[],
        respond=lambda spec: _result(),
        owner=seeded_app_both["analyst_token"],
        admin=seeded_app_both["admin_token"],
    )

    def preview_shot(spec: dict, *, timeout: float) -> dict:
        world.specs.append(spec)
        return world.respond(spec)

    monkeypatch.setattr(runner_client, "preview_shot", preview_shot)
    world.app_id = _app()
    yield world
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

    data_apps_repo().record_deploy(pg.app_id, "def456")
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
    assert pg.client.get(url, headers=_auth(pg.owner)).status_code == 200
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

    repo = data_app_screenshots_repo()
    scheduled: list[float] = []
    monkeypatch.setattr(app_screenshots, "_kick_at", scheduled.append)
    monkeypatch.setattr(app_screenshots, "_wake_artifact_previews", lambda: None)
    deployment_id = _deploy(pg.app_id)
    pg.respond = lambda spec: _result(blank=True)

    _drain_once()

    waiting = repo.get(pg.app_id, deployment_id)
    assert (waiting["status"], waiting["outcome"], waiting["attempts"]) == ("queued", "blank", 1)
    assert len(scheduled) == 1 and 29 <= scheduled[0] <= 32

    pg.respond = lambda spec: _result()
    _due(pg.app_id)
    _drain_once()

    assert _picture(pg.app_id)["deployment_id"] == deployment_id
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
    assert not repo.enqueue(pg.app_id, deployment_id, "backfill", deadline_s=900)
    assert len(pg.specs) == 3


def test_a_superseded_job_does_not_queue_the_wake_redeploy_that_replaced_it(pg):
    from app.render import app_screenshots
    from src.repositories import data_app_screenshots_repo

    repo = data_app_screenshots_repo()
    _deploy(pg.app_id)
    woken = _deploy(pg.app_id, "wake-redeploy")

    assert _run() == "superseded"

    assert repo.get(pg.app_id, woken) is None
    assert app_screenshots.sweep()["queued_backfill"] == 0
    assert pg.specs == []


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


def test_an_artifact_preview_queued_during_an_app_screenshot_runs_right_after_it(pg, monkeypatch):
    from app.render import app_screenshots, previews
    from src.repositories import artifact_previews_repo, data_app_screenshots_repo

    woken: list[str] = []
    monkeypatch.setattr(previews, "kick", lambda: woken.append("previews"))
    monkeypatch.setattr(app_screenshots, "_kick_at", lambda delay: None)
    _deploy(pg.app_id)

    def queue_a_preview_during_capture(spec: dict) -> dict:
        with data_app_screenshots_repo().engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO artifacts (id, share_id, owner_user_id, title) VALUES ('art1', 'sh1', 'analyst1', 't')"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_previews (artifact_id, version_number, status, reason) "
                    "VALUES ('art1', 1, 'queued', 'new_version')"
                )
            )
        assert artifact_previews_repo().claim(lease_s=120, max_attempts=3) is None
        return _result()

    pg.respond = queue_a_preview_during_capture
    _drain_once()

    assert woken == ["previews"]
    assert artifact_previews_repo().claim(lease_s=120, max_attempts=3) is not None

    monkeypatch.setattr(previews, "drain", lambda: 1)
    monkeypatch.setattr(app_screenshots, "kick", lambda: woken.append("app_screenshots"))
    assert previews._drain_lock.acquire(blocking=False)
    previews._again.set()
    previews._drain_then_release()
    assert woken == ["previews", "app_screenshots"]
