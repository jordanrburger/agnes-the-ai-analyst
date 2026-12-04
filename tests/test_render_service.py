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
    "source": "component",
    "text": "1,200",
    "separators": ",.",
    "unverifiable": None,
    "row": None,
}
_PERSON_ROW = {"id": "person1", "email": "person@test.com", "role": "analyst"}
_ORIGIN = {"k": "claims", "claims": {}, "digest": "d" * 64}
_SAME = {"k": "claims", "claims": {}, "digest": "d" * 64}
_OTHER = {"k": "claims", "claims": {}, "digest": "e" * 64}


def _traced_job(report: list[dict]) -> dict:
    return {
        "id": "j1",
        "status": "done",
        "target_kind": "artifact",
        "artifact_id": "art1",
        "user_id": "person1",
        "version_number": 2,
        "config": {"ref": "art1", "trace": True, "origin": _ORIGIN},
        "report": report,
    }


@pytest.fixture
def readable(jobs, monkeypatch):
    artifact = {"id": "art1", "data_mode": "shared"}
    monkeypatch.setattr(jobs, "evidence_index", lambda job_id: [], raising=False)
    monkeypatch.setattr(service, "_readable_artifact", lambda user, ref: (artifact, "read"))
    monkeypatch.setattr("app.render.grants.job_level", lambda job, art, for_data=False: (_PERSON_ROW, "read"))
    return artifact


def test_r4_a_render_trace_keeps_no_raw_values_and_reads_them_again_for_the_caller(jobs, readable, monkeypatch):
    import json

    from src.artifacts import number_trace

    base = {"label": "desktop", "width": 1280, "height": 800, "ready": True, "http_status": 200, "png_b64": _shot()}
    raw_trace = {
        "state": "collected",
        "generation_at_trace": 3,
        "generation_at_screenshot": 3,
        "total": 2,
        "elements": [_TRACED_CELL, {**_TRACED_CELL, "selector": "#other", "value": 1200}],
    }
    service._finish(
        "j1", status="done", results=[{**base, "trace": raw_trace} for _ in range(2)], data_applicable=True, traced=True
    )
    (finished,) = jobs.finished
    stored = finished["report"][0]["trace"]
    assert stored["elements"] == [_TRACED_CELL] and stored["dropped"] == 1
    assert "1200" not in json.dumps(stored)

    revoked = {"now": False}
    calls: list = []

    def resolve(artifact, bindings, viewer, **kw):
        calls.append((viewer, kw["version"], len(bindings)))
        if revoked["now"]:
            return [number_trace.answer(b, "refused", "audience_exceeded") for b in bindings]
        return [number_trace.answer(b, "resolved", None, 1200) for b in bindings]

    monkeypatch.setattr(number_trace, "resolve", resolve)
    job = _traced_job(finished["report"])

    view = service.public_view(job, PERSON, _SAME)
    first = view["viewports"][0]["trace"]
    assert (first["elements"][0]["value"], first["elements"][0]["verdict"]) == (1200, "verified")
    assert view["trace_summary"] == {"verified": 2, "mismatch": 0, "unverified": 0}
    reader, version, count = calls[0]
    assert (reader["id"], reader["credential_surface"], version, count) == ("person1", "stack", 2, 2)
    revoked["now"] = True
    later = service.public_view(job, PERSON, _SAME)["viewports"][0]["trace"]
    assert later["elements"][0]["state"] == "refused" and "value" not in later["elements"][0]
    assert len(calls) == 2

    stranger = service.public_view(job, {"id": "someone-else"}, _SAME)["viewports"][0]["trace"]
    assert stranger["elements"][0]["reason"] == "access_changed" and len(calls) == 2


def test_f1_a_pat_caller_reads_back_the_viewer_result_its_render_kept(jobs, readable, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.render import grants
    from src.artifacts import result_records
    from src.artifacts.live_data import LiveDataService

    job = _traced_job([{"trace": {"state": "collected", "elements": [{**_TRACED_CELL, "result": "v1"}]}}])
    render_reader = grants._with_context(_PERSON_ROW, job)
    entry = {
        "result_id": "v1",
        "binding": {
            "artifact_id": "art1",
            "query": "revenue",
            "mode": "viewer",
            "reader": "person1",
            "credential": result_records.credential_scope(render_reader),
        },
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "refreshed_at": datetime.now(UTC).isoformat(),
        "columns": ["value"],
        "rows": [[1200]],
        "row_count": 1,
    }
    live = object.__new__(LiveDataService)
    live._viewer_record = lambda result_id: entry
    live.refuse_view_as_passthrough = lambda artifact, user: None
    live.manifest = lambda artifact: type("M", (), {"names": frozenset({"revenue"})})()
    live._result_withheld = lambda *args: None
    live.outlived = lambda artifact, record: False
    live.viewer_inspection_gate = lambda artifact, user, http_request=None, rendered_version=None: None
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    monkeypatch.setattr(
        "src.artifacts.filtered_runs.filtered_runs",
        lambda consumer: type("R", (), {"action_result": lambda *a, **k: None})(),
    )
    readable["data_mode"] = "viewer"
    pat = {**PERSON, "token_type": "pat", "pat_kind": "pat", "pat_scope": ""}

    restricted = {**pat, "pat_scope": "read:artifacts"}
    other = service.public_view(job, restricted, _OTHER)["viewports"][0]["trace"]["elements"][0]
    assert other["state"] == "expired" and "value" not in other
    cell = service.public_view(job, pat, _SAME)["viewports"][0]["trace"]["elements"][0]
    assert (cell["state"], cell["value"], cell["verdict"], cell["observed_by"]) == (
        "resolved",
        1200,
        "verified",
        "render",
    )


def test_a_stored_trace_is_capped_in_utf8_bytes_and_drops_malformed_elements():
    import json

    from app.render import trace

    wide = [{**_TRACED_CELL, "selector": f"#c{i}", "text": "界" * 200} for i in range(40)]
    broken = [{**_TRACED_CELL, "source": []}, {**_TRACED_CELL, "format": []}]
    kept = trace.stored(
        {"state": "collected", "elements": broken + wide}, reported=True, max_elements=500, max_bytes=16384
    )
    assert kept["dropped"] == 2 and kept["truncated"] is True and 0 < len(kept["elements"]) < 40
    assert len(json.dumps(kept).encode("utf-8")) <= 16384
    small = [{"query": "q", "field": "v", "text": "11", "selector": f"#s{i}"} for i in range(100)]
    fitted = trace.stored({"state": "collected", "elements": small}, reported=True, max_elements=500, max_bytes=16384)
    assert len(json.dumps(fitted).encode("utf-8")) <= 16384 and fitted["truncated"] is True


def test_r13_a_trace_needs_the_switch_and_an_artifact_and_a_finished_trace_stays_readable(jobs, readable, monkeypatch):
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
    monkeypatch.setattr("src.artifacts.number_trace.resolve", lambda *a, **k: [])
    stored = {"state": "collected", "elements": [], "total": 0}
    view = service.public_view(_traced_job([{"trace": stored}]), PERSON)
    assert view["viewports"][0]["trace"]["state"] == "collected"
