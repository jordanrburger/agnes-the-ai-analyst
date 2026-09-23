"""Version summaries over the main-origin REST API — real Postgres, real gating.

What the ROUTES add on top of the service (pinned in
``tests/artifacts/test_summaries_service.py``): the body fields on create and
version submit, the head summary on ``GET /api/artifacts/{id}`` and on every
list row, the ``q``/``keyword`` search, the ``PATCH .../summary`` access
rules and error shapes, and the DuckDB fail-clean. Setup follows
``tests/db_pg/test_artifacts_list_api_pg.py``.
"""

from __future__ import annotations

import pytest

from tests.db_pg.test_artifacts_api_pg import _auth, _other_user, _skip_unless_pg


@pytest.fixture(autouse=True)
def _publications_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.publications_object_store", lambda: store)
    monkeypatch.setenv("AGNES_PUBLICATIONS_ENABLED", "1")
    monkeypatch.setenv("AGNES_PUBLICATIONS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_PUBLICATIONS_EXTERNAL_ACCESS", "allow")


def _create(c, tok, title: str, **extra) -> dict:
    r = c.post("/api/artifacts", json={"markdown": f"# {title}\n\nbody", "title": title, **extra}, headers=tok)
    assert r.status_code == 201, r.text
    return r.json()


def _ids(resp) -> set[str]:
    assert resp.status_code == 200, resp.text
    return {row["id"] for row in resp.json()["data"]}


def test_create_with_summary_is_shown_on_get_and_in_the_list(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, me, "Q3", summary="Revenue by region for the board.", keywords=["Revenue", "Q3"])

    got = c.get(f"/api/artifacts/{pub['id']}", headers=me).json()
    assert got["head_summary"] == "Revenue by region for the board."
    assert got["head_keywords"] == ["revenue", "q3"] and got["head_summary_source"] == "author"

    row = c.get("/api/artifacts", headers=me).json()["data"][0]
    assert row["head_summary"] == "Revenue by region for the board." and row["head_keywords"] == ["revenue", "q3"]

    v1 = c.get(f"/api/artifacts/{pub['id']}/versions/1", headers=me).json()
    assert v1["summary"] == "Revenue by region for the board."


def test_a_new_version_without_a_summary_clears_the_head_summary(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, me, "Q3", summary="Old.")
    r = c.post(f"/api/artifacts/{pub['id']}/versions", json={"markdown": "# Q3\n\nv2", "base_version": 1}, headers=me)
    assert r.status_code == 201, r.text
    assert c.get(f"/api/artifacts/{pub['id']}", headers=me).json()["head_summary"] is None

    r = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"markdown": "# Q3\n\nv3", "base_version": 2, "summary": "Third.", "keywords": ["three"]},
        headers=me,
    )
    assert r.status_code == 201 and r.json()["summary"] == "Third."
    assert c.get(f"/api/artifacts/{pub['id']}", headers=me).json()["head_keywords"] == ["three"]


def test_search_matches_summary_and_keywords_and_keyword_filters(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    churn = _create(c, me, "Alpha", summary="Churn by cohort.", keywords=["retention"])
    sales = _create(c, me, "Bravo", summary="Pipeline coverage.", keywords=["sales"])

    assert _ids(c.get("/api/artifacts", params={"q": "cohort"}, headers=me)) == {churn["id"]}
    assert _ids(c.get("/api/artifacts", params={"q": "SALES"}, headers=me)) == {sales["id"]}
    assert _ids(c.get("/api/artifacts", params={"keyword": " Retention "}, headers=me)) == {churn["id"]}
    bad = c.get("/api/artifacts", params={"keyword": "k" * 41}, headers=me)
    assert bad.status_code == 400 and bad.json()["detail"]["error"] == "invalid_content"


def test_over_long_summary_on_create_is_a_400(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.post("/api/artifacts", json={"markdown": "# x", "summary": "x" * 2001}, headers=me)
    assert r.status_code == 400 and r.json()["detail"]["error"] == "invalid_content"
    r = c.post("/api/artifacts", json={"markdown": "# x", "keywords": [f"k{i}" for i in range(21)]}, headers=me)
    assert r.status_code == 400


def test_patch_summary_owner_edits_reader_is_refused_stranger_gets_404(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    shared = _create(c, me, "Shared", instance_audience="everyone", visibility="instance")
    private = _create(c, me, "Private")

    r = c.patch(f"/api/artifacts/{shared['id']}/versions/1/summary", json={"summary": "Edited."}, headers=me)
    assert r.status_code == 200, r.text
    assert r.json()["summary"] == "Edited." and r.json()["summary_source"] == "author"

    r = c.patch(f"/api/artifacts/{shared['id']}/versions/1/summary", json={"keywords": ["A", "b"]}, headers=me)
    assert r.json()["summary"] == "Edited." and r.json()["keywords"] == ["a", "b"]

    # A plain reader of an everyone-visible artifact is neither author nor manager.
    r = c.patch(f"/api/artifacts/{shared['id']}/versions/1/summary", json={"summary": "Hijack."}, headers=other)
    assert r.status_code == 403 and r.json()["detail"]["error"] == "insufficient_level"
    # An artifact the caller cannot see at all is the usual existence non-leak.
    r = c.patch(f"/api/artifacts/{private['id']}/versions/1/summary", json={"summary": "x"}, headers=other)
    assert r.status_code == 404

    r = c.patch(f"/api/artifacts/{shared['id']}/versions/9/summary", json={"summary": "x"}, headers=me)
    assert r.status_code == 404
    r = c.patch(f"/api/artifacts/{shared['id']}/versions/1/summary", json={"summary": "x" * 2001}, headers=me)
    assert r.status_code == 400

    r = c.patch(f"/api/artifacts/{shared['id']}/versions/1/summary", json={"summary": None}, headers=me)
    assert r.json()["summary"] is None and r.json()["summary_source"] is None


def test_patch_summary_fails_clean_on_duckdb(state_backend, seeded_app_both):
    if state_backend != "duckdb":
        pytest.skip("the DuckDB fail-clean contract")
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.patch("/api/artifacts/pub_x/versions/1/summary", json={"summary": "x"}, headers=me)
    assert r.status_code == 501
    assert r.json()["error"] == "requires_postgres_backend"
