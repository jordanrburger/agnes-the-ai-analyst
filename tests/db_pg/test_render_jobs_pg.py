from __future__ import annotations

import base64

import pytest

from tests.db_pg.test_artifact_import_pg import _artifacts_env, _auth, _pg, fake_store  # noqa: F401

pytestmark = pytest.mark.pg_only

HTML = "<!doctype html><html><body><h1>Q3 revenue</h1></body></html>"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _switch(monkeypatch, on: bool = True) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: on if name == "artifact_content_and_design_separation" else real(name),
    )


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _switch(monkeypatch)
    monkeypatch.setattr("app.render.service.kick", lambda: None)
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="viewer1", email="viewer@test.com", name="Viewer")
    return {
        "c": seeded_app_both["client"],
        "owner": _auth(seeded_app_both["analyst_token"]),
        "other": _auth(create_access_token("viewer1", "viewer@test.com")),
    }


def _artifact(env) -> str:
    made = env["c"].post("/api/artifacts", json={"html": HTML}, headers=env["owner"])
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _queue(env, aid: str) -> dict:
    response = env["c"].post("/api/render-jobs", json={"artifact_id": aid}, headers=env["owner"])
    assert response.status_code == 202, response.text
    return response.json()


def _run(monkeypatch, result) -> dict:
    from app.render import service
    from src.repositories import render_jobs_repo

    calls: list[dict] = []

    def fake_run(spec: dict, *, timeout: float) -> dict:
        calls.append(spec)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr("app.render.runner_client.run", fake_run)
    job = render_jobs_repo().claim_next(max_running=2, timeout_s=60)
    assert job is not None
    service.execute(job)
    return calls[0]


def test_switch_off_refuses_new_render_jobs(env, monkeypatch):
    aid = _artifact(env)
    _switch(monkeypatch, on=False)

    response = env["c"].post("/api/render-jobs", json={"artifact_id": aid}, headers=env["owner"])

    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "render_disabled"


def test_a_private_artifact_the_caller_cannot_read_is_refused(env):
    aid = _artifact(env)

    response = env["c"].post("/api/render-jobs", json={"artifact_id": aid}, headers=env["other"])

    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "artifact_not_found"


def test_a_render_that_times_out_is_a_failed_run_not_a_page_finding(env, monkeypatch):
    aid = _artifact(env)
    job = _queue(env, aid)

    spec = _run(monkeypatch, {"ok": False, "error": "timeout"})

    assert spec["allow_hosts"] == ["hub.agnes.example.com"] and spec["allow_ports"] == [443]
    assert spec["capacity"] == 2 and spec["limits"]["memory_mb"] == 1024
    assert all("/embed?g=" in target["url"] for target in spec["targets"])
    got = env["c"].get(f"/api/render-jobs/{job['id']}", headers=env["owner"]).json()
    assert (got["status"], got["error"], got["outcome"]) == ("failed", "timeout", None)


def test_evidence_is_visible_only_to_the_caller_that_asked(env, monkeypatch):
    aid = _artifact(env)
    job = _queue(env, aid)
    shot = base64.b64encode(PNG).decode()
    _run(
        monkeypatch,
        {
            "ok": True,
            "results": [
                {
                    "label": "desktop",
                    "width": 1280,
                    "height": 800,
                    "ready": True,
                    "timed_out": False,
                    "console_errors": ["Uncaught TypeError: x is undefined"],
                    "page_errors": [],
                    "failed_requests": [],
                    "png_b64": shot,
                }
            ],
        },
    )
    path = f"/api/render-jobs/{job['id']}"

    mine = env["c"].get(path, headers=env["owner"])
    theirs = env["c"].get(path, headers=env["other"])
    their_shot = env["c"].get(f"{path}/screenshots/0", headers=env["other"])
    my_shot = env["c"].get(f"{path}/screenshots/0", headers=env["owner"])

    assert mine.status_code == 200
    body = mine.json()
    assert (body["status"], body["outcome"]) == ("done", "errors_found")
    assert body["target"]["version"] == 1 and body["target"]["version_sha256"]
    assert body["viewports"][0]["screenshot"]["url"] == f"{path}/screenshots/0"
    assert theirs.status_code == 404
    assert their_shot.status_code == 404
    assert my_shot.status_code == 200 and my_shot.content == PNG


def test_a_full_queue_answers_429(env, monkeypatch):
    from app.render.settings import RenderSettings

    monkeypatch.setattr(
        "app.render.service.settings",
        lambda: RenderSettings(
            max_concurrent=1,
            max_queued=1,
            max_per_caller=5,
            timeout_seconds=60,
            retention_minutes=60,
            browser_memory_mb=1024,
            browser_cpus=1.0,
            browser_pids=512,
            browser_tmp_mb=256,
        ),
    )
    aid = _artifact(env)
    _queue(env, aid)

    response = env["c"].post("/api/render-jobs", json={"artifact_id": aid}, headers=env["owner"])

    assert response.status_code == 429
    assert response.json()["detail"]["error"] == "render_queue_full"


def test_a_busy_runner_puts_the_render_back_in_the_queue_instead_of_failing_it(env, monkeypatch):
    from app.render.runner_client import RenderRunnerError

    aid = _artifact(env)
    job = _queue(env, aid)

    _run(monkeypatch, RenderRunnerError("render_runner_busy"))

    got = env["c"].get(f"/api/render-jobs/{job['id']}", headers=env["owner"]).json()
    assert (got["status"], got["error"]) == ("queued", None)


def test_an_agent_credential_of_an_unsupported_kind_cannot_queue_renders(env):
    from app.auth.session_principal import ChannelPrincipal
    from app.render import service
    from app.render.policy import RenderRefused

    channel = ChannelPrincipal(
        session_id="s",
        channel_id="c",
        thread_id="t",
        agent_id="a",
        member_user_ids=("analyst1",),
        turn_id="turn",
        attempt=1,
        actor_user_id="analyst1",
        intersection={},
    )

    with pytest.raises(RenderRefused) as refused:
        service.submit(
            channel,
            url="https://example.com",
            artifact_id=None,
            version=None,
            viewports=None,
            wait_ms=None,
            color_scheme=None,
            full_page=False,
        )
    assert refused.value.code == "render_principal_not_supported"
