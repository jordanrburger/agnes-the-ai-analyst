# ruff: noqa: F811  (the re-exported `fake_store` fixture is requested by name)
"""The viewer-data gate over REST, end to end on Postgres:

- ``PUT .../data-settings {data_mode: viewer}`` needs an approved live-data
  author (``403 viewer_data_author_not_approved`` otherwise);
- ``GET .../code-review``, ``POST .../code-review/rerun`` (Editor rules) and
  the admin's ``POST /api/admin/artifacts/{id}/code-review`` (reason
  required, audited without the reason's text).

The model is never called: no server-side LLM is configured here, so a
version with script lands in ``needs_admin`` — the "no model" path the
product explicitly supports (an admin approves each version).
"""

from __future__ import annotations

import pytest

from tests.db_pg.test_artifacts_data_settings_api import (  # noqa: F401  (fixtures re-exported)
    _artifacts_env,
    _auth,
    _skip_unless_pg,
    fake_store,
)

pytestmark = pytest.mark.pg_only

HTML = "<html><body><p id=n></p><script>Agnes.data('q').then(r => { n.textContent = r.rows.length; });</script>"


@pytest.fixture
def no_model(monkeypatch):
    def _none(cfg=None):
        raise ValueError("no model configured")

    monkeypatch.setattr("src.artifacts.code_review._extractor", _none)


def _approve_author(user_id: str) -> None:
    from src.artifacts.viewer_authors import authors_group_id
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member(user_id, authors_group_id(), source="admin")


def _run_pending(pub_id: str, number: int = 1) -> dict:
    from src.artifacts.code_review import run_code_review_job
    from src.repositories import artifacts_repo

    version = artifacts_repo().get_version(pub_id, number)
    return run_code_review_job({"artifact_id": pub_id, "number": number, "run": version["code_review_run"]})


def test_viewer_mode_needs_an_approved_author_then_an_admin_decision(
    state_backend, seeded_app_both, fake_store, no_model
):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    tok, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    pub = c.post("/api/artifacts", json={"html": HTML}, headers=tok).json()

    refused = c.put(f"/api/artifacts/{pub['id']}/data-settings", json={"data_mode": "viewer"}, headers=tok)
    assert refused.status_code == 403, refused.text
    detail = refused.json()["detail"]
    assert detail["error"] == "viewer_data_author_not_approved"
    assert "Artifact live-data authors" in detail["hint"]

    _approve_author("analyst1")
    ok = c.put(f"/api/artifacts/{pub['id']}/data-settings", json={"data_mode": "viewer"}, headers=tok)
    assert ok.status_code == 200, ok.text

    status = c.get(f"/api/artifacts/{pub['id']}/code-review", headers=tok).json()
    assert status["state"] == "pending" and status["applies"] is True
    assert status["author"]["approved"] is True and status["data_released"] is False

    busy = c.post(f"/api/artifacts/{pub['id']}/code-review/rerun", json={}, headers=tok)
    assert busy.status_code == 409 and busy.json()["detail"]["error"] == "code_review_in_progress"

    assert _run_pending(pub["id"])["state"] == "needs_admin"
    status = c.get(f"/api/artifacts/{pub['id']}/code-review", headers=tok).json()
    assert status["state"] == "needs_admin" and status["automatic"] is False
    assert "no server-side model" in status["note"]

    # The owner cannot re-run an admin-held verdict ...
    forbidden = c.post(f"/api/artifacts/{pub['id']}/code-review/rerun", json={}, headers=tok)
    assert forbidden.status_code == 403
    # ... nor use the admin route.
    as_owner = c.post(
        f"/api/admin/artifacts/{pub['id']}/code-review", json={"decision": "approve", "reason": "x"}, headers=tok
    )
    assert as_owner.status_code == 403

    no_reason = c.post(
        f"/api/admin/artifacts/{pub['id']}/code-review", json={"decision": "approve", "reason": ""}, headers=admin
    )
    assert no_reason.status_code == 422
    approved = c.post(
        f"/api/admin/artifacts/{pub['id']}/code-review",
        json={"decision": "approve", "reason": "read the script, it only renders the count"},
        headers=admin,
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["state"] == "approved" and body["data_released"] is True and body["previous_state"] == "needs_admin"
    assert body["reviewer"].startswith("admin:")
    # The raw id stays internal; the panel shows a name/email instead.
    assert not body["reviewer_display"].startswith("admin:")

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="artifact.code_review.override", resource=pub["id"])
    assert rows, "the override is audited"
    params = rows[0].get("params") or {}
    if isinstance(params, str):
        import json

        params = json.loads(params)
    assert params["decision"] == "approve" and params["reason_chars"] > 0
    assert "read the script" not in str(params)  # the reason's text stays on the version

    revoked = c.post(
        f"/api/admin/artifacts/{pub['id']}/code-review",
        json={"decision": "revoke", "reason": "new concern", "version": 1},
        headers=admin,
    )
    assert revoked.status_code == 200 and revoked.json()["state"] == "needs_admin"


def _age_reader_result(pub_id: str, user_id: str, seconds: int) -> None:
    import json
    from datetime import datetime, timedelta

    from src.artifacts.live_data import live_data_service
    from src.repositories import artifacts_repo

    live = live_data_service()
    key = live._viewer_cache_key(artifacts_repo().get(pub_id), {"id": user_id})
    payload = json.loads(live.cache.kv_get(key))

    def back(stamp):
        return (datetime.fromisoformat(stamp) - timedelta(seconds=seconds)).isoformat() if stamp else stamp

    payload["refreshed_at"] = back(payload.get("refreshed_at"))
    for entry in payload["results"].values():
        for field in ("refreshed_at", "last_attempt_at"):
            entry[field] = back(entry.get(field))
    live.cache.kv_set(key, json.dumps(payload), ttl_s=86400)


def test_an_agent_read_of_a_due_kept_result_answers_it_with_as_of_and_due_without_refreshing(
    state_backend, seeded_app_both, fake_store, no_model
):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    tok, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    queries = [{"name": "one", "sql": "SELECT 1 AS x", "description": "A constant"}]
    pub = c.post("/api/artifacts", json={"html": HTML, "queries": queries}, headers=tok).json()
    _approve_author("analyst1")
    assert (
        c.put(f"/api/artifacts/{pub['id']}/data-settings", json={"data_mode": "viewer"}, headers=tok).status_code == 200
    )
    c.get(f"/api/artifacts/{pub['id']}/code-review", headers=tok)
    _run_pending(pub["id"])
    approved = c.post(
        f"/api/admin/artifacts/{pub['id']}/code-review",
        json={"decision": "approve", "reason": "renders a constant"},
        headers=admin,
    )
    assert approved.status_code == 200, approved.text

    first = c.get(f"/api/artifacts/{pub['id']}/data/one", headers=tok)
    assert first.status_code == 200, first.text
    fresh = first.json()
    assert fresh["rows"] == [[1]] and fresh["due"] is False and fresh["as_of"] == fresh["refreshed_at"]

    _age_reader_result(pub["id"], "analyst1", 3 * 3600)
    later = c.get(f"/api/artifacts/{pub['id']}/data/one", headers=tok).json()
    assert later["rows"] == [[1]] and later["due"] is True and later["as_of"] == later["refreshed_at"]
    assert later["refreshed_at"] < fresh["refreshed_at"]


def test_code_review_of_a_missing_version_is_404(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"html": HTML}, headers=tok).json()
    assert c.get(f"/api/artifacts/{pub['id']}/code-review?version=9", headers=tok).status_code == 404
    # No viewer mode: the check does not apply, and nothing was requested.
    status = c.get(f"/api/artifacts/{pub['id']}/code-review", headers=tok).json()
    assert status["applies"] is False and status["state"] is None


def test_a_review_is_claimed_before_older_background_work_and_a_rerun_keeps_its_job(
    state_backend, seeded_app_both, fake_store
):
    _skip_unless_pg(state_backend)
    from src.artifacts.code_review import JOB_KIND
    from src.repositories import artifacts_repo, jobs_repo

    c = seeded_app_both["client"]
    tok, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    jobs_repo().enqueue("client-session-projection", {"session_id": "s-0"})
    _approve_author("analyst1")
    pub = c.post("/api/artifacts", json={"html": HTML}, headers=tok).json()
    c.put(f"/api/artifacts/{pub['id']}/data-settings", json={"data_mode": "viewer"}, headers=tok)
    run = artifacts_repo().get_version(pub["id"], 1)["code_review_run"]

    rerun = c.post(f"/api/artifacts/{pub['id']}/code-review/rerun", json={}, headers=admin)
    assert rerun.status_code == 200, rerun.text
    assert artifacts_repo().get_version(pub["id"], 1)["code_review_run"] == run

    claimed = jobs_repo().claim_next(kinds=["client-session-projection", JOB_KIND], worker_id="t")
    assert claimed["kind"] == JOB_KIND and claimed["payload_json"]["run"] == run
