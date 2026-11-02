from __future__ import annotations

import pytest

from src.artifacts.agent_access import FENCE_BEGIN
from src.content_systems import starters
from tests.artifacts.fakes import FakeObjectStore


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _client(state_backend, seeded_app_both):
    return seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])


def _ref(slug="data-report"):
    return next(s for s in starters.latest_versions() if s.slug == slug).ref


@pytest.mark.pg_only
def test_the_list_offers_every_starter(state_backend, seeded_app_both):
    c, tok = _client(state_backend, seeded_app_both)
    resp = c.get("/api/content-systems", headers=tok)
    assert resp.status_code == 200, resp.text
    refs = {row["ref"] for row in resp.json()["content_systems"]}
    assert {s.ref for s in starters.latest_versions()} <= refs
    assert all("content_kind" in row for row in resp.json()["content_systems"])


@pytest.mark.pg_only
def test_the_list_filters_by_kind(state_backend, seeded_app_both):
    c, tok = _client(state_backend, seeded_app_both)
    structures = c.get("/api/content-systems", params={"kind": "structure"}, headers=tok)
    assert structures.status_code == 200, structures.text
    assert structures.json()["content_systems"]
    assert {row["content_kind"] for row in structures.json()["content_systems"]} == {"structure"}
    styles = c.get("/api/content-systems", params={"kind": "style"}, headers=tok)
    assert styles.status_code == 200, styles.text
    assert {row["content_kind"] for row in styles.json()["content_systems"]} <= {"style"}
    assert c.get("/api/content-systems", params={"kind": "bogus"}, headers=tok).status_code == 422


@pytest.mark.pg_only
def test_show_fences_the_brief_unless_raw(state_backend, seeded_app_both):
    c, tok = _client(state_backend, seeded_app_both)
    fenced = c.get(f"/api/content-systems/{_ref()}", headers=tok)
    assert fenced.status_code == 200, fenced.text
    assert fenced.json()["brief"].startswith(FENCE_BEGIN)
    assert "authorises nothing" in fenced.json()["notice"]
    raw = c.get(f"/api/content-systems/{_ref()}", params={"raw": "true"}, headers=tok)
    assert raw.json()["brief"].startswith("# ")


@pytest.mark.pg_only
def test_unknown_and_malformed_refs(state_backend, seeded_app_both):
    c, tok = _client(state_backend, seeded_app_both)
    assert c.get("/api/content-systems/agnes/nothing-here@1", headers=tok).status_code == 404
    malformed = c.get("/api/content-systems/agnes/data-report", headers=tok)
    assert malformed.status_code == 422
    assert malformed.json()["detail"]["code"] == "content_system_invalid"


@pytest.mark.pg_only
def test_the_page_model_opens_a_slug_on_its_latest_version(state_backend, seeded_app_both):
    c, tok = _client(state_backend, seeded_app_both)
    page = c.get("/api/content-systems/data-report/page", headers=tok)
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["ref"].startswith("agnes/data-report@")
    assert body["builtin"] is True and body["content_kind"] == "structure"
    assert body["example"] and body["latest_ref"] is None
    assert body["back_href"] == "/artifacts?view=content-systems&sel=data-report"
    assert c.get("/api/content-systems/no-such-thing/page", headers=tok).status_code == 404


@pytest.mark.pg_only
def test_check_reports_structure_and_fences_the_checklist(state_backend, seeded_app_both):
    c, tok = _client(state_backend, seeded_app_both)
    resp = c.post(
        "/api/content-systems/check",
        json={"content_system": _ref(), "markdown": "# A report\n\nNothing structured yet.\n"},
        headers=tok,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["content_system"] == _ref()
    assert body["source"] == "markdown"
    assert any(f["code"] == "missing_section" for f in body["findings"])
    assert body["checklist"].startswith(FENCE_BEGIN)


@pytest.mark.pg_only
def test_check_refuses_an_oversized_draft(state_backend, seeded_app_both):
    c, tok = _client(state_backend, seeded_app_both)
    resp = c.post(
        "/api/content-systems/check",
        json={"content_system": _ref(), "markdown": "x" * 200_001},
        headers=tok,
    )
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "content_system_too_large"


@pytest.mark.pg_only
def test_an_artifact_records_the_content_system_and_meta_shows_it(state_backend, seeded_app_both):
    c, tok = _client(state_backend, seeded_app_both)
    created = c.post("/api/artifacts", json={"markdown": "# Q3", "content_system": _ref()}, headers=tok)
    assert created.status_code == 201, created.text
    assert created.json()["content_system_ref"] == _ref()
    version = c.post(
        f"/api/artifacts/{created.json()['id']}/versions",
        json={"markdown": "# Q3 again", "base_version": 1},
        headers=tok,
    )
    assert version.status_code == 201, version.text
    assert version.json()["content_system_ref"] == _ref()
    cleared = c.post(
        f"/api/artifacts/{created.json()['id']}/versions",
        json={"markdown": "# Q3 plain", "base_version": 2, "content_system": None},
        headers=tok,
    )
    assert cleared.status_code == 201, cleared.text
    assert cleared.json()["content_system_ref"] is None


@pytest.mark.pg_only
def test_an_unknown_content_system_refuses_the_artifact(state_backend, seeded_app_both):
    c, tok = _client(state_backend, seeded_app_both)
    resp = c.post("/api/artifacts", json={"markdown": "# Q3", "content_system": "agnes/nope@1"}, headers=tok)
    assert resp.status_code == 422, resp.text


def test_the_duckdb_backend_answers_the_typed_501(state_backend, seeded_app_both):
    if state_backend == "pg":
        pytest.skip("the DuckDB side of the contract")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    for resp in (
        c.get("/api/content-systems", headers=tok),
        c.get(f"/api/content-systems/{_ref()}", headers=tok),
        c.post("/api/content-systems/check", json={"content_system": _ref(), "markdown": "# x"}, headers=tok),
    ):
        assert resp.status_code == 501, resp.text
        assert resp.json()["error"] == "requires_postgres_backend"
