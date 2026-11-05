from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.artifacts.links import run_index_job
from tests.db_pg.test_artifact_import_pg import _auth, _export, _knowledge, _one, _pg, _post, _run, _sql
from tests.db_pg.test_artifact_import_pg import fake_store  # noqa: F401
from tests.db_pg.test_artifacts_api_pg import _other_user

pytestmark = pytest.mark.pg_only

_ACTOR = {"id": "analyst1", "agent_id": None, "level": "owner"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch, fake_store):  # noqa: F811
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _artifact(c, tok) -> str:
    created = c.post("/api/artifacts", json={"markdown": "# Plan\n\nBody", "title": "Plan"}, headers=tok)
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _page(c, tok, aid, **extra) -> dict:
    made = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Appendix", "markdown": "# Appx", **extra}, headers=tok)
    assert made.status_code == 201, made.text
    return made.json()


def _rows(page_id: str) -> list[dict]:
    return _sql(
        "SELECT number, summary, keywords, summary_source FROM artifact_page_versions "
        "WHERE page_id = :p ORDER BY number",
        p=page_id,
    )


def test_page_revisions_carry_summary_and_keywords_and_empty_differs_from_omitted(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _artifact(c, tok)
    page = _page(c, tok, aid, summary="  First take.  ", keywords=["Alpha", "beta"])
    assert page["summary"] == "First take." and page["keywords"] == ["alpha", "beta"]
    url = f"/api/artifacts/{aid}/pages/{page['id']}/versions"

    bare = c.post(url, json={"markdown": "# Appx two", "base_version": 1}, headers=tok)
    assert bare.status_code == 201, bare.text
    assert bare.json()["summary"] is None and bare.json()["keywords"] == ["alpha", "beta"]

    cleared = c.post(url, json={"markdown": "# Appx three", "base_version": 2, "keywords": []}, headers=tok)
    assert cleared.status_code == 201, cleared.text
    assert cleared.json()["keywords"] == []

    after = c.post(url, json={"markdown": "# Appx four", "base_version": 3}, headers=tok)
    assert after.json()["keywords"] == []

    rows = _rows(page["id"])
    assert [(r["summary"], r["keywords"], r["summary_source"]) for r in rows] == [
        ("First take.", ["alpha", "beta"], "author"),
        (None, ["alpha", "beta"], None),
        (None, [], None),
        (None, None, None),
    ]
    listed = c.get(url, headers=tok).json()["data"]
    assert {v["number"]: v["summary"] for v in listed}[1] == "First take."


def test_a_retried_page_publish_keeps_the_first_metadata_and_one_revision(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.pages import ArtifactPagesService
    from src.artifacts.service import service

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _artifact(c, tok)
    page = _page(c, tok, aid)
    pages = ArtifactPagesService(service())
    first = pages.publish(
        actor=_ACTOR, artifact_id=aid, page_id=page["id"], markdown="# Two", base_version=1,
        publish_token="wc:1:2", summary="Kept", keywords=["kept"],
    )
    again = pages.publish(
        actor=_ACTOR, artifact_id=aid, page_id=page["id"], markdown="# Two", base_version=1,
        publish_token="wc:1:2", summary="Different", keywords=["other"],
    )
    assert first["number"] == again["number"] == 2
    rows = _rows(page["id"])
    assert len(rows) == 2 and rows[1]["summary"] == "Kept" and rows[1]["keywords"] == ["kept"]


def test_the_switch_off_refuses_page_metadata_and_stores_nothing(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _artifact(c, tok)
    _knowledge(monkeypatch, on=False)
    made = c.post(
        f"/api/artifacts/{aid}/pages", json={"title": "A", "markdown": "# A", "summary": "No", "keywords": ["x"]},
        headers=tok,
    )
    assert made.status_code == 404
    assert _one("SELECT count(*) FROM artifact_page_versions WHERE summary IS NOT NULL") == 0


def test_a_person_without_access_cannot_set_page_metadata(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _artifact(c, tok)
    page = _page(c, tok, aid)
    stranger = _auth(_other_user(state_backend))
    refused = c.post(
        f"/api/artifacts/{aid}/pages/{page['id']}/versions",
        json={"markdown": "# Hijack", "base_version": 1, "summary": "Nope"},
        headers=stranger,
    )
    assert refused.status_code == 404
    assert [r["summary"] for r in _rows(page["id"])] == [None]


def test_page_summary_and_keywords_round_trip_through_an_archive(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    owner, importer = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    aid = _artifact(c, owner)
    page = _page(c, owner, aid, summary="Appendix summary.", keywords=["appendix"])
    url = f"/api/artifacts/{aid}/pages/{page['id']}/versions"
    assert c.post(url, json={"markdown": "# Two", "base_version": 1, "keywords": []}, headers=owner).status_code == 201
    assert c.post(url, json={"markdown": "# Three", "base_version": 2}, headers=owner).status_code == 201

    accepted = _post(c, importer, _export(c, owner, aid))
    assert accepted.status_code == 202, accepted.text
    new = accepted.json()["artifact_id"]
    assert _run(new)["status"] == "complete"

    copied = _sql(
        "SELECT pv.number, pv.summary, pv.keywords, pv.summary_source FROM artifact_page_versions pv "
        "JOIN artifact_pages p ON p.id = pv.page_id WHERE p.artifact_id = :a AND p.kind = 'page' ORDER BY pv.number",
        a=new,
    )
    assert [(r["summary"], r["keywords"], r["summary_source"]) for r in copied] == [
        ("Appendix summary.", ["appendix"], "author"),
        (None, [], None),
        (None, None, None),
    ]


def test_page_metadata_is_in_the_knowledge_bundle_but_never_in_the_artifact_wide_search(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _artifact(c, tok)
    page = _page(c, tok, aid, summary="Quokka budget notes.", keywords=["marsupial"])
    run_index_job({})
    assert c.get("/api/artifacts", params={"q": "marsupial"}, headers=tok).json()["data"] == []

    knowledge = c.get(f"/api/artifacts/{aid}/knowledge", headers=tok)
    assert knowledge.status_code == 200, knowledge.text
    entry = next(p for p in knowledge.json()["pages"]["data"] if p["id"] == page["id"])
    assert entry["summary"] == "Quokka budget notes." and entry["keywords"] == ["marsupial"]

    assert c.delete(f"/api/artifacts/{aid}/pages/{page['id']}", headers=tok).status_code == 204
    _knowledge(monkeypatch, on=False)
    run_index_job({})
    assert c.get("/api/artifacts", params={"q": "marsupial"}, headers=tok).json()["data"] == []


def test_the_downgrade_refuses_while_a_page_revision_holds_metadata(state_backend, pg_engine):
    _pg(state_backend)
    from tests.db_pg.test_artifact_home_page_pg import _cfg
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, "0481_artifact_page_metadata")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u9', 'u9@example.com') ON CONFLICT DO NOTHING"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, visibility, instance_audience, "
                "reader_menu) VALUES ('dg', 'dg', 'u9', 't', 'instance', 'shared', true)"
            )
        )
        conn.execute(
            sa.text("INSERT INTO artifact_pages (id, artifact_id, title, head_version, latest_version) VALUES ('ap_dg', 'dg', 'P', 1, 1)")
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_page_versions (page_id, number, state, title, html_key, source_key, summary) "
                "VALUES ('ap_dg', 1, 'live', 'P', 'h', 's', 'kept')"
            )
        )
    with pytest.raises(Exception, match="carry a summary or keywords"):
        command.downgrade(cfg, "0480_artifact_page_comments")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifact_page_versions SET summary = NULL"))
    command.downgrade(cfg, "0480_artifact_page_comments")
    command.upgrade(cfg, "head")
