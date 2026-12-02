from __future__ import annotations

import pytest

from app.render import service
from app.render.policy import RenderRefused
from app.render.settings import RenderSettings

PERSON = {"id": "person1", "email": "person@test.com"}


def _settings() -> RenderSettings:
    return RenderSettings(
        max_concurrent=2,
        max_queued=10,
        max_per_caller=2,
        timeout_seconds=60,
        retention_minutes=60,
        browser_memory_mb=1024,
        browser_cpus=1.0,
        browser_pids=512,
        browser_tmp_mb=256,
    )


class _Jobs:
    def __init__(self, job: dict | None = None) -> None:
        self.job = job
        self.enqueued: list[dict] = []
        self.finished: list[dict] = []

    def get(self, job_id: str) -> dict | None:
        return self.job

    def enqueue(self, job: dict, **limits) -> dict:
        self.enqueued.append(job)
        return {**job, "status": "queued"}

    def finish(self, job_id: str, **outcome) -> bool:
        self.finished.append(outcome)
        return True


@pytest.fixture
def jobs(monkeypatch):
    repo = _Jobs()
    monkeypatch.setattr(service, "_repo", lambda: repo)
    monkeypatch.setattr(service, "enabled", lambda: True)
    monkeypatch.setattr(service, "settings", _settings)
    monkeypatch.setattr(service, "kick", lambda: None)
    return repo


def _submit(**target):
    return service.submit(
        PERSON,
        url=target.get("url"),
        artifact_id=target.get("artifact_id"),
        version=target.get("version"),
        viewports=None,
        wait_ms=target.get("wait_ms"),
        color_scheme=None,
        full_page=False,
    )


def test_a_version_with_a_url_is_refused(jobs):
    with pytest.raises(RenderRefused) as refused:
        _submit(url="https://example.com/", version=3)

    assert (refused.value.status, refused.value.code) == (422, "invalid_render_target")
    assert jobs.enqueued == []


def test_an_omitted_version_renders_the_greatest_live_version_not_the_pinned_head(jobs, monkeypatch):
    artifact = {"id": "art1", "share_id": "s1", "head_version": 10}

    class _Artifacts:
        def list_versions(self, artifact_id, *, states):
            return [{"number": 10}, {"number": 12}, {"number": 11}]

        def get_version(self, artifact_id, number):
            return {"state": "live", "html_sha256": f"h{number}"}

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Artifacts())
    monkeypatch.setattr(service, "_reader_host", lambda: "hub.example.com")
    monkeypatch.setattr(service, "_readable_artifact", lambda user, ref: (artifact, "read"))

    _submit(artifact_id="s1")

    queued = jobs.enqueued[0]
    assert (queued["version_number"], queued["version_sha256"]) == (12, "h12")
    assert queued["config"]["ref"] == "s1"


def test_a_public_link_caller_is_rechecked_by_the_reference_it_used(jobs, monkeypatch):
    from app.render import principal as render_principal

    jobs.job = {
        "id": "j1",
        "caller_key": render_principal.caller_key(PERSON),
        "target_kind": "artifact",
        "artifact_id": "art1",
        "config": {"ref": "share_current"},
        "status": "done",
        "expires_at": None,
    }
    seen: list[str] = []

    def readable(user, ref):
        seen.append(ref)
        if ref != "share_current":
            raise RenderRefused(404, "artifact_not_found")
        return {"id": "art1"}, "read"

    monkeypatch.setattr(service, "_readable_artifact", readable)

    assert service.job_for_caller(PERSON, "j1")["id"] == "j1"
    assert seen == ["share_current"]


def test_a_rotated_link_or_a_different_artifact_ends_access_to_the_job(jobs, monkeypatch):
    from app.render import principal as render_principal

    jobs.job = {
        "id": "j1",
        "caller_key": render_principal.caller_key(PERSON),
        "target_kind": "artifact",
        "artifact_id": "art1",
        "config": {"ref": "share_old"},
        "status": "done",
        "expires_at": None,
    }
    monkeypatch.setattr(service, "_readable_artifact", lambda user, ref: ({"id": "art_other"}, "read"))

    with pytest.raises(RenderRefused):
        service.job_for_caller(PERSON, "j1")


def test_wait_zero_reaches_the_runner_as_zero(jobs, monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(service, "_targets", lambda job, cfg: ([], service.plan_for_reader("https://hub.example.com")))
    monkeypatch.setattr(
        "app.render.runner_client.run", lambda spec, timeout: sent.append(spec) or {"ok": True, "results": []}
    )

    service.execute({"id": "j1", "config": {"wait_ms": 0}})

    assert sent[0]["wait_ms"] == 0


def test_horizontal_overflow_counts_as_a_finding():
    clean = {"ready": True, "http_status": 200}

    assert not service._has_findings(clean)
    assert service._has_findings({**clean, "horizontal_overflow": True})


def test_a_viewport_skipped_at_the_deadline_still_serialises():
    from app.api.render import RenderViewportOut

    skipped = RenderViewportOut.model_validate({"label": "phone", "skipped": "deadline"})

    assert (skipped.skipped, skipped.width) == ("deadline", 0)


def test_render_jobs_on_duckdb_answer_the_typed_501(tmp_path, monkeypatch):
    from app import switches
    from tests.db_pg._parity_sweep_util import build_seeded_client

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: True if name == "artifact_content_and_design_separation" else real(name),
    )
    client, token = build_seeded_client("duckdb", tmp_path, monkeypatch, None)
    headers = {"Authorization": f"Bearer {token}"}

    created = client.post("/api/render-jobs", json={"url": "https://example.com/"}, headers=headers)
    polled = client.get(f"/api/render-jobs/{'d' * 32}", headers=headers)

    assert (created.status_code, created.json()["error"]) == (501, "requires_postgres_backend")
    assert (polled.status_code, polled.json()["error"]) == (501, "requires_postgres_backend")


def test_a_render_whose_live_data_did_not_load_is_a_finding_not_a_clean_render(jobs):
    import base64

    shot = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16).decode()
    pending = {"name": "kpi", "state": "pending", "rows": None, "generation": 1}
    observed = {"has_data": True, "settled": False, "manifest": {"state": "ready"}, "queries": [pending]}
    base = {"label": "desktop", "width": 1280, "height": 800, "ready": True, "http_status": 200, "png_b64": shot}

    service._finish("j1", status="done", results=[{**base}], data_applicable=False)
    service._finish(
        "j2",
        status="done",
        results=[{**base, "live_data": {"runtime": True, "observed": observed, "timed_out": True}}],
        data_applicable=True,
    )
    service._finish("j3", status="done", results=[{**base, "live_data": {"runtime": False}}], data_applicable=True)

    clean, slow, blind = jobs.finished
    assert clean["outcome"] == "rendered" and clean["report"][0]["live_data"]["state"] == "not_applicable"
    assert slow["outcome"] == "errors_found"
    assert slow["report"][0]["live_data"]["queries"][0]["reason"] == "still_running"
    assert blind["outcome"] == "errors_found" and blind["report"][0]["live_data"]["state"] == "unobservable"


def test_a_job_claimed_before_the_switch_went_off_is_cancelled_without_running_or_evidence(jobs, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(service, "enabled", lambda: False)
    monkeypatch.setattr("app.render.runner_client.run", lambda spec, timeout: calls.append(spec) or {"ok": True})

    assert service.execute({"id": "j1", "target_kind": "artifact", "artifact_id": "art1", "config": {}}) == "cancelled"

    assert calls == []
    assert jobs.finished == [
        {"status": "cancelled", "outcome": None, "error": "cancelled_switch_off", "report": [], "evidence": []}
    ]


def _shot() -> str:
    import base64

    return base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16).decode()


def test_a_runner_older_than_the_app_reports_unobservable_without_failing_the_render(jobs):
    base = {"label": "desktop", "width": 1280, "height": 800, "ready": True, "http_status": 200, "png_b64": _shot()}

    service._finish("j1", status="done", results=[{**base}], data_applicable=True)

    (finished,) = jobs.finished
    assert finished["outcome"] == "rendered"
    assert finished["report"][0]["live_data"] == {
        "state": "unobservable",
        "reason": "runner_without_live_data",
        "queries": [],
    }


def test_a_render_whose_credential_cannot_be_followed_reports_its_data_as_refused(jobs):
    base = {"label": "desktop", "width": 1280, "height": 800, "ready": True, "http_status": 200, "png_b64": _shot()}

    service._finish(
        "j1",
        status="done",
        results=[{**base, "live_data": {"runtime": False}}],
        data_applicable=True,
        data_unbound=True,
    )

    (finished,) = jobs.finished
    assert finished["outcome"] == "errors_found"
    assert finished["report"][0]["live_data"]["reason"] == "credential_not_bindable"


def test_the_runner_gets_the_jobs_absolute_deadline_and_the_capture_reserve(jobs, monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(service, "_targets", lambda job, cfg: ([], service.plan_for_reader("https://hub.example.com")))
    monkeypatch.setattr(
        "app.render.runner_client.run", lambda spec, timeout: sent.append(spec) or {"ok": True, "results": []}
    )

    service.execute({"id": "j1", "config": {}, "deadline_at": "2026-12-01T12:00:00+00:00"})

    from datetime import UTC, datetime

    assert sent[0]["deadline_at"] == datetime(2026, 12, 1, 12, tzinfo=UTC).timestamp()
    assert sent[0]["capture_reserve_s"] == 10
    assert sent[0]["live_data"] is False


_TRACED_CELL = {
    "selector": "#kpi",
    "query": "revenue",
    "result": "r1",
    "key_field": None,
    "key": None,
    "field": "value",
    "format": "number",
    "text": "1,200",
    "source": "component",
}


def test_r4_a_render_trace_keeps_no_raw_values_and_reads_them_again_for_the_caller(jobs, monkeypatch):
    import json

    from src.artifacts import number_trace

    base = {"label": "desktop", "width": 1280, "height": 800, "ready": True, "http_status": 200, "png_b64": _shot()}
    raw_trace = {
        "state": "collected",
        "generation_at_trace": 3,
        "generation_at_screenshot": 3,
        "total": 2,
        "hidden": 1,
        "untraced": 0,
        "elements": [_TRACED_CELL, {**_TRACED_CELL, "selector": "#other", "value": 1200}],
    }
    service._finish("j1", status="done", results=[{**base, "trace": raw_trace}], data_applicable=True, traced=True)
    (finished,) = jobs.finished
    stored = finished["report"][0]["trace"]
    assert stored["elements"] == [_TRACED_CELL] and stored["dropped"] == 1
    assert "1200" not in json.dumps(stored)

    revoked = {"now": False}
    seen: list = []

    def resolve(artifact, bindings, viewer, **_kw):
        seen.append(viewer)
        if revoked["now"]:
            return [number_trace.answer(b, "refused", "audience_exceeded") for b in bindings]
        return [number_trace.answer(b, "resolved", None, 1200) for b in bindings]

    monkeypatch.setattr(number_trace, "resolve", resolve)
    monkeypatch.setattr(jobs, "evidence_index", lambda job_id: [], raising=False)
    monkeypatch.setattr(service, "_traced_artifact", lambda job: {"id": "art1", "data_mode": "shared"})
    job = {"id": "j1", "status": "done", "target_kind": "artifact", "artifact_id": "art1", "report": finished["report"]}

    first = service.public_view(job, PERSON)["viewports"][0]["trace"]
    assert (first["elements"][0]["value"], first["elements"][0]["verdict"], first["verified"]) == (1200, "verified", 1)
    revoked["now"] = True
    later = service.public_view(job, PERSON)["viewports"][0]["trace"]
    assert later["elements"][0]["state"] == "refused" and "value" not in later["elements"][0]
    assert seen == [PERSON, PERSON]


def test_r13_a_trace_needs_the_switch_and_an_artifact_and_a_finished_trace_stays_readable(jobs, monkeypatch):
    def submit(**over):
        args = {"url": None, "artifact_id": "art1", "version": None, "viewports": None, "wait_ms": None}
        return service.submit(PERSON, color_scheme=None, full_page=False, trace=True, **{**args, **over})

    with pytest.raises(RenderRefused) as by_url:
        submit(url="https://example.com", artifact_id=None)
    assert (by_url.value.status, by_url.value.code) == (422, "invalid_render_target")
    with pytest.raises(RenderRefused) as bad_selector:
        submit(selector="x" * 301)
    assert bad_selector.value.code == "invalid_trace_selector"

    sent: list[dict] = []
    monkeypatch.setattr(service, "_targets", lambda job, cfg: ([], service.plan_for_reader("https://hub.example.com")))
    monkeypatch.setattr(service, "_data_applicable", lambda job: True)
    monkeypatch.setattr(
        "app.render.runner_client.run", lambda spec, timeout: sent.append(spec) or {"ok": True, "results": []}
    )
    service.execute({"id": "j1", "config": {"trace": True, "trace_selector": "#main"}})
    assert (sent[0]["trace"], sent[0]["trace_selector"], sent[0]["trace_max_elements"]) == (True, "#main", 500)

    monkeypatch.setattr(service, "enabled", lambda: False)
    with pytest.raises(RenderRefused) as off:
        submit()
    assert (off.value.status, off.value.code) == (404, "render_disabled")
    monkeypatch.setattr(jobs, "evidence_index", lambda job_id: [], raising=False)
    monkeypatch.setattr(service, "_traced_artifact", lambda job: None)
    stored = {"state": "collected", "elements": [_TRACED_CELL], "total": 1}
    job = {
        "id": "j1",
        "status": "done",
        "target_kind": "artifact",
        "artifact_id": "art1",
        "report": [{"trace": stored}],
    }
    readable = service.public_view(job, PERSON)["viewports"][0]["trace"]
    assert readable["elements"][0]["state"] == "not_found" and readable["unverified"] == 1
