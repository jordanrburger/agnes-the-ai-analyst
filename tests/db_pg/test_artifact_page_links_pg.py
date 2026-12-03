from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifact_import_pg import (  # noqa: F401
    _artifacts_env,
    _auth,
    _export,
    _import_now,
    _knowledge,
    _one,
    _pg,
    _service,
    _sql,
    fake_store,
)

pytestmark = pytest.mark.pg_only

REPO_ROOT = Path(__file__).resolve().parents[2]
OWNER = {"id": "analyst1", "agent_id": None, "level": "owner"}


def _home_id(artifact_id: str) -> str:
    return "ap_" + hashlib.md5(f"home:{artifact_id}".encode()).hexdigest()


def _link(target: str) -> str:
    return f"[x](agnes-page:{target})"


def _page(c, tok, aid: str, title: str, markdown: str) -> str:
    made = c.post(f"/api/artifacts/{aid}/pages", json={"title": title, "markdown": markdown}, headers=tok)
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _publish(c, tok, aid: str, markdown: str, base: int, page: str | None = None):
    url = f"/api/artifacts/{aid}/versions" if page is None else f"/api/artifacts/{aid}/pages/{page}/versions"
    made = c.post(url, json={"markdown": markdown, "base_version": base}, headers=tok)
    assert made.status_code == 201, made.text
    return made.json()


def _links(c, tok, aid: str, page: str):
    return c.get(f"/api/artifacts/{aid}/pages/{page}/links", headers=tok)


def _back(c, tok, aid: str, page: str) -> list[str]:
    response = _links(c, tok, aid, page)
    assert response.status_code == 200, response.text
    return [row["page_id"] for row in response.json()["backlinks"]]


def _out(c, tok, aid: str, page: str) -> list[tuple[str, str]]:
    response = _links(c, tok, aid, page)
    assert response.status_code == 200, response.text
    return [(row["target"], row["state"]) for row in response.json()["outgoing"]]


def _rows(aid: str) -> list[tuple]:
    rows = _sql(
        "SELECT page_id, revision, ordinal, target_ref FROM artifact_revision_links WHERE artifact_id = :a "
        "ORDER BY page_id, revision, ordinal",
        a=aid,
    )
    return [tuple(r.values()) for r in rows]


def test_outgoing_and_backlinks_follow_the_displayed_revision_of_each_page(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    appendix = _page(c, tok, aid, "Appendix", "# Appendix")
    notes = _page(c, tok, aid, "Notes", f"see {_link(appendix)} and [home](agnes-page:home) and {_link(_home_id(aid))}")
    _publish(c, tok, aid, f"# Plan\n\n{_link(appendix)} {_link(notes)} {_link(_home_id(aid))}", 1)

    assert sorted(_back(c, tok, aid, appendix)) == sorted(["home", notes])
    assert _back(c, tok, aid, notes) == ["home"]
    assert _back(c, tok, aid, "home") == [notes]
    assert _back(c, tok, aid, _home_id(aid)) == [notes]
    assert _out(c, tok, aid, notes) == [(appendix, "live"), ("home", "live"), (_home_id(aid), "live")]
    body = _links(c, tok, aid, appendix).json()
    assert body["complete"] is True and body["revision"] == 1 and body["outgoing"] == []
    assert {row["title"] for row in body["backlinks"]} == {"Plan", "Notes"}

    _publish(c, tok, aid, "No links any more", 1, page=notes)
    assert _back(c, tok, aid, appendix) == ["home"]
    assert _out(c, tok, aid, notes) == []


def test_a_link_to_a_page_that_does_not_exist_yet_is_stored_and_resolves_when_it_is_published(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.pages import ArtifactPagesService

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    later = "ap_" + "1" * 32
    source = _page(c, tok, aid, "Source", f"future {_link(later)}")
    assert _out(c, tok, aid, source) == [(later, "unresolved")]
    before = _rows(aid)

    ArtifactPagesService(_service()).publish_planned(
        actor=OWNER,
        artifact_id=aid,
        page_id=later,
        position=1,
        title="Later",
        markdown="# Later",
        publish_token="wc:later:1",
    )

    assert _rows(aid) == before
    assert _out(c, tok, aid, source) == [(later, "live")]
    assert _back(c, tok, aid, later) == [source]


def test_a_finalize_that_lands_after_a_newer_revision_does_not_change_the_displayed_edges(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.pages import ArtifactPagesService
    from src.artifacts.service import ArtifactsService

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    first = _page(c, tok, aid, "First", "# First")
    second = _page(c, tok, aid, "Second", "# Second")
    source = _page(c, tok, aid, "Source", "no links yet")

    entered, release = threading.Event(), threading.Event()
    real = ArtifactsService._upload_version_blobs

    def gated(self, **kwargs):
        if kwargs["source_key"].endswith(f"{source}/v2/source.md"):
            entered.set()
            assert release.wait(30)
        return real(self, **kwargs)

    monkeypatch.setattr(ArtifactsService, "_upload_version_blobs", gated)
    errors: list[BaseException] = []

    def slow() -> None:
        try:
            ArtifactPagesService(_service()).publish(
                actor=OWNER, artifact_id=aid, page_id=source, markdown=f"old {_link(first)}", base_version=1
            )
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=slow)
    worker.start()
    try:
        assert entered.wait(30)
        newer = ArtifactPagesService(_service()).publish(
            actor=OWNER, artifact_id=aid, page_id=source, markdown=f"new {_link(second)}", base_version=2
        )
        assert newer["number"] == 3
    finally:
        release.set()
        worker.join(60)
    assert not errors, errors

    assert _one("SELECT head_version FROM artifact_pages WHERE id = :p", p=source) == 3
    assert _out(c, tok, aid, source) == [(second, "live")]
    assert _back(c, tok, aid, first) == []
    assert _back(c, tok, aid, second) == [source]
    assert [r[1:] for r in _rows(aid) if r[0] == source] == [(2, 0, first), (3, 0, second)]


def test_pinning_the_home_to_an_older_revision_switches_its_edges_and_unpinning_restores_them(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    one = _page(c, tok, aid, "One", "# One")
    two = _page(c, tok, aid, "Two", "# Two")
    _publish(c, tok, aid, f"# Plan {_link(one)}", 1)
    _publish(c, tok, aid, f"# Plan {_link(two)}", 2)
    assert _back(c, tok, aid, one) == [] and _back(c, tok, aid, two) == ["home"]

    assert c.put(f"/api/artifacts/{aid}/head", json={"mode": "pinned", "number": 2}, headers=tok).status_code == 200
    assert _back(c, tok, aid, one) == ["home"] and _back(c, tok, aid, two) == []
    assert _out(c, tok, aid, "home") == [(one, "live")]

    assert c.put(f"/api/artifacts/{aid}/head", json={"mode": "latest"}, headers=tok).status_code == 200
    assert _back(c, tok, aid, one) == [] and _back(c, tok, aid, two) == ["home"]


def test_trashing_a_source_hides_it_from_everyone_and_restoring_it_brings_it_back(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from tests.db_pg.test_artifacts_api_pg import _shared_with_reader

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub, reader = _shared_with_reader(c, owner, "# Plan")
    aid = pub["id"]
    target = _page(c, owner, aid, "Target", "# Target")
    source = _page(c, owner, aid, "Source", f"to {_link(target)}")
    assert _back(c, owner, aid, target) == [source] and _back(c, reader, aid, target) == [source]

    assert c.delete(f"/api/artifacts/{aid}/pages/{source}", headers=owner).status_code == 204
    assert _back(c, reader, aid, target) == []
    assert _back(c, owner, aid, target) == []
    assert _links(c, owner, aid, target).json()["complete"] is True

    assert c.post(f"/api/artifacts/{aid}/pages/{source}/restore", headers=owner).status_code == 204
    assert _back(c, reader, aid, target) == [source]
    assert _back(c, owner, aid, target) == [source]


def test_trashing_a_target_makes_the_edge_unresolved_for_readers_and_trashed_for_editors(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from tests.db_pg.test_artifacts_api_pg import _shared_with_reader

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub, reader = _shared_with_reader(c, owner, "# Plan")
    aid = pub["id"]
    target = _page(c, owner, aid, "Target", "# Target")
    source = _page(c, owner, aid, "Source", f"to {_link(target)}")
    assert c.delete(f"/api/artifacts/{aid}/pages/{target}", headers=owner).status_code == 204

    assert _out(c, reader, aid, source) == [(target, "unresolved")]
    assert _out(c, owner, aid, source) == [(target, "trashed")]
    leaked = _links(c, reader, aid, source).json()["outgoing"][0]
    assert {k: v for k, v in leaked.items() if v is not None} == {"target": target, "state": "unresolved"}

    assert c.post(f"/api/artifacts/{aid}/pages/{target}/restore", headers=owner).status_code == 204
    assert _out(c, reader, aid, source) == [(target, "live")]


def test_an_imported_artifact_carries_the_links_of_every_revision_and_old_ids_resolve_through_aliases(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    appendix = _page(c, tok, aid, "Appendix", "# Appendix")
    notes = _page(c, tok, aid, "Notes", f"a {_link(appendix)}")
    _publish(c, tok, aid, f"# Plan {_link(appendix)}", 1)
    _publish(c, tok, aid, f"# Plan 2 {_link(notes)}", 2)
    _publish(c, tok, aid, f"more {_link(appendix)} {_link('home')}", 1, page=notes)
    archive = _export(c, tok, aid)

    copy = _import_now(c, tok, archive)
    assert copy != aid
    pages = {
        r["title"]: r["id"]
        for r in _sql("SELECT id, title FROM artifact_pages WHERE artifact_id = :a AND kind = 'page'", a=copy)
    }
    scans = _one("SELECT count(*) FROM artifact_revision_link_scans WHERE artifact_id = :a", a=copy)
    assert scans == _one("SELECT count(*) FROM artifact_revision_link_scans WHERE artifact_id = :a", a=aid) == 6
    assert [r[1:] for r in _rows(copy) if r[0] == pages["Notes"]] == [
        (1, 0, appendix),
        (2, 0, appendix),
        (2, 1, "home"),
    ]

    assert _back(c, tok, copy, pages["Appendix"]) == [pages["Notes"]]
    assert _back(c, tok, copy, pages["Notes"]) == ["home"]
    assert _links(c, tok, copy, pages["Appendix"]).json()["complete"] is True


def test_the_backfill_resumes_after_an_interruption_and_ends_with_the_same_rows(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import revision_links

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    one = _page(c, tok, aid, "One", "# One")
    two = _page(c, tok, aid, "Two", f"to {_link(one)}")
    _publish(c, tok, aid, f"# Plan {_link(one)} {_link(two)}", 1)
    _publish(c, tok, aid, f"updated {_link(two)}", 1, page=one)
    expected = _rows(aid)
    assert expected

    _sql("DELETE FROM artifact_revision_link_scans WHERE artifact_id = :a", a=aid)
    assert _rows(aid) == []
    _sql("DELETE FROM jobs WHERE kind = 'artifacts-index'")
    status = _links(c, tok, aid, one)
    assert status.status_code == 200 and status.json()["complete"] is False
    assert (
        _one("SELECT count(*) FROM jobs WHERE kind = 'artifacts-index' AND payload_json LIKE '%links_backfill%'") == 1
    )

    store = _service().store
    real_get = store.get_bytes
    broken = {"key": None}

    def flaky(key):
        if key == broken["key"]:
            raise RuntimeError("store is down")
        return real_get(key)

    monkeypatch.setattr(store, "get_bytes", flaky)
    broken["key"] = _one(
        "SELECT source_key FROM artifact_page_versions WHERE page_id = :p AND number = 2",
        p=one,
    )
    assert revision_links.run_backfill(_service())["failed"] == 1
    assert _links(c, tok, aid, one).json()["complete"] is False
    partial = _rows(aid)
    assert partial and partial != expected

    broken["key"] = None
    _sql("UPDATE artifact_revision_link_scans SET retry_at = now() - interval '1 second' WHERE NOT done")
    second = revision_links.run_backfill(_service())
    assert second["scanned"] >= 1
    assert _rows(aid) == expected
    assert _links(c, tok, aid, one).json()["complete"] is True
    assert revision_links.run_backfill(_service())["scanned"] == 0
    assert _rows(aid) == expected


def test_a_revision_over_the_cap_keeps_its_first_links_and_marks_the_answer_incomplete(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import revision_links

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    pages = [_page(c, tok, aid, f"P{i}", f"# P{i}") for i in range(3)]
    monkeypatch.setattr(revision_links, "max_links", lambda: 2)
    _publish(c, tok, aid, " ".join(_link(p) for p in pages), 1)

    body = _links(c, tok, aid, "home").json()
    assert [row["target"] for row in body["outgoing"]] == pages[:2]
    assert body["truncated"] is True and body["truncation"] == "links" and body["complete"] is False


def test_the_routes_answer_404_while_the_switch_is_off_and_after_access_is_revoked(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from tests.db_pg.test_artifacts_api_pg import _shared_with_reader

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub, reader = _shared_with_reader(c, owner, "# Plan")
    aid = pub["id"]
    page = _page(c, owner, aid, "Notes", "# Notes")
    assert _links(c, reader, aid, page).status_code == 200

    _sql("DELETE FROM artifact_user_grants WHERE artifact_id = :id AND user_id = 'reader1'", id=aid)
    assert _links(c, reader, aid, page).status_code == 404

    _knowledge(monkeypatch, False)
    off = _links(c, owner, aid, page)
    assert off.status_code == 404 and off.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"


def test_an_unpublished_or_foreign_page_has_no_links_to_read(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    other = c.post("/api/artifacts", json={"markdown": "# Other"}, headers=tok).json()["id"]
    foreign = _page(c, tok, other, "Foreign", "# Foreign")
    mine = _page(c, tok, aid, "Mine", f"cross {_link(foreign)}")

    assert _links(c, tok, aid, foreign).status_code == 404
    assert _out(c, tok, aid, mine) == [(foreign, "unresolved")]
    assert _back(c, tok, other, foreign) == []


def test_the_knowledge_bundle_counts_backlinks_per_page(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    target = _page(c, tok, aid, "Target", "# Target")
    _page(c, tok, aid, "A", f"to {_link(target)}")
    _publish(c, tok, aid, f"# Plan {_link(target)}", 1)

    pages = c.get(f"/api/artifacts/{aid}/knowledge", headers=tok).json()["pages"]
    counts = {row["id"]: row["backlink_count"] for row in pages["data"]}
    assert counts[target] == 2 and counts["home"] == 0 and pages["backlinks_complete"] is True


def test_deleting_an_artifact_with_links_and_aliases_removes_every_link_row(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    page = _page(c, tok, aid, "Notes", "# Notes")
    _publish(c, tok, aid, f"# Plan {_link(page)}", 1)
    copy = _import_now(c, tok, _export(c, tok, aid))
    for artifact in (aid, copy):
        assert _one("SELECT count(*) FROM artifact_revision_links WHERE artifact_id = :a", a=artifact) > 0
        _service().trash(actor=OWNER, artifact_id=artifact)
        _service().purge(actor=OWNER, artifact_id=artifact)
    for table in ("artifact_revision_links", "artifact_revision_link_scans", "artifact_page_aliases", "artifact_pages"):
        assert _one(f"SELECT count(*) FROM {table} WHERE artifact_id IN (:a, :b)", a=aid, b=copy) == 0


def test_deleting_a_home_revision_removes_its_links(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    page = _page(c, tok, aid, "Notes", "# Notes")
    _publish(c, tok, aid, f"# Plan {_link(page)}", 1)
    _publish(c, tok, aid, "# Plan 3", 2)
    assert c.delete(f"/api/artifacts/{aid}/versions/2", headers=tok).status_code == 204
    assert [r for r in _rows(aid) if r[0] == _home_id(aid)] == []
    assert _one("SELECT count(*) FROM artifact_revision_link_scans WHERE page_id = :h", h=_home_id(aid)) == 2


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_the_downgrade_refuses_while_link_rows_exist_and_runs_without_them(pg_engine):
    from alembic import command

    engine = pg_engine
    command.upgrade(_cfg(str(engine.url)), "heads")
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'a@example.com') ON CONFLICT DO NOTHING"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, visibility, instance_audience, "
                "reader_menu) VALUES ('art1', 'art1', 'u1', 't', 'instance', 'shared', true)"
            )
        )
        home = _home_id("art1")
        conn.execute(
            sa.text("INSERT INTO artifact_revision_link_scans (artifact_id, page_id, revision) VALUES ('art1', :h, 1)"),
            {"h": home},
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_revision_links (artifact_id, page_id, revision, ordinal, target_ref) "
                "VALUES ('art1', :h, 1, 0, 'home')"
            ),
            {"h": home},
        )
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_revision_links (artifact_id, page_id, revision, ordinal, target_ref) "
                "VALUES ('art1', :h, 1, 1, 'nonsense')"
            ),
            {"h": home},
        )
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_revision_links (artifact_id, page_id, revision, ordinal, target_ref) "
                "VALUES ('art1', :h, 7, 0, 'home')"
            ),
            {"h": home},
        )
    cfg = _cfg(str(engine.url))
    with pytest.raises(Exception, match="refusing to drop artifact_revision_links"):
        command.downgrade(cfg, "0485_artifact_page_metadata")
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_revision_link_scans"))
    command.downgrade(cfg, "0485_artifact_page_metadata")
    assert "artifact_revision_links" not in sa.inspect(engine).get_table_names()
    command.upgrade(cfg, "heads")


def test_a_historical_revision_that_failed_once_is_scanned_by_the_retry_and_a_missing_blob_ends_as_unreadable(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import revision_links

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    one = _page(c, tok, aid, "One", "# One")
    _publish(c, tok, aid, f"# Plan {_link(one)}", 1)
    _publish(c, tok, aid, "# Plan again", 2)
    _sql("DELETE FROM artifact_revision_link_scans WHERE artifact_id = :a", a=aid)

    store = _service().store
    real_get = store.get_bytes
    v1 = _one("SELECT source_key FROM artifact_versions WHERE artifact_id = :a AND number = 1", a=aid)
    v2 = _one("SELECT source_key FROM artifact_versions WHERE artifact_id = :a AND number = 2", a=aid)
    state = {"mode": "fail"}

    def flaky(key):
        if key == v1 and state["mode"] == "fail":
            raise RuntimeError("store is down")
        if key == v2 and state["mode"] == "gone":
            return None
        return real_get(key)

    monkeypatch.setattr(store, "get_bytes", flaky)
    assert revision_links.run_backfill(_service())["failed"] == 1
    done = "SELECT count(*) FROM artifact_revision_link_scans WHERE artifact_id = :a AND done"
    assert _one(done, a=aid) == 3
    pending = _sql("SELECT attempts, retry_at > now() AS waiting FROM artifact_revision_link_scans WHERE NOT done")
    assert [(r["attempts"], r["waiting"]) for r in pending] == [(1, True)]
    assert revision_links.run_backfill(_service())["scanned"] == 0
    assert _links(c, tok, aid, one).json()["complete"] is True

    scheduled: list = []
    monkeypatch.setattr(
        revision_links, "enqueue_backfill", lambda *, continuation=False, run_at=None: scheduled.append(run_at)
    )
    monkeypatch.setattr(revision_links, "BACKFILL_BACKOFF_S", 1)
    _sql("UPDATE artifact_revision_link_scans SET retry_at = NULL WHERE NOT done")
    _sql("DELETE FROM artifact_revision_link_scans WHERE NOT done")
    runs = 0
    while runs < 12:
        runs += 1
        scheduled.clear()
        revision_links.run_backfill(_service())
        if not scheduled:
            break
        assert len(scheduled) == 1 and scheduled[0] is not None
        pending = _one("SELECT min(retry_at) FROM artifact_revision_link_scans WHERE NOT done")
        assert scheduled[0] == pending
        _sql("UPDATE artifact_revision_link_scans SET retry_at = now() - interval '1 second' WHERE NOT done")
    assert runs == 5
    final = _sql(
        "SELECT done, unreadable, attempts FROM artifact_revision_link_scans WHERE page_id = :h AND revision = 1",
        h=_home_id(aid),
    )
    assert final == [{"done": True, "unreadable": True, "attempts": 5}]
    assert _links(c, tok, aid, one).json()["complete"] is True

    state["mode"] = "gone"
    _sql("DELETE FROM artifact_revision_link_scans WHERE page_id = :h AND revision = 2", h=_home_id(aid))
    assert revision_links.run_backfill(_service())["scanned"] >= 1
    assert _one(
        "SELECT unreadable FROM artifact_revision_link_scans WHERE page_id = :h AND revision = 2", h=_home_id(aid)
    )
    assert (
        _one("SELECT count(*) FROM artifact_revision_links WHERE page_id = :h AND revision = 2", h=_home_id(aid)) == 0
    )
    assert _one(done, a=aid) == 4


def test_a_run_whose_last_scan_exhausts_its_attempts_still_continues_while_revisions_remain(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import revision_links

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    _publish(c, tok, aid, "# Plan 2", 1)
    _sql("DELETE FROM artifact_revision_link_scans WHERE artifact_id = :a", a=aid)
    home = _home_id(aid)
    _sql(
        "INSERT INTO artifact_revision_link_scans (artifact_id, page_id, revision, done, attempts, retry_at) "
        "VALUES (:a, :h, 2, false, 4, now() - interval '1 second')",
        a=aid,
        h=home,
    )
    store = _service().store
    real_get = store.get_bytes
    failing = _one("SELECT source_key FROM artifact_versions WHERE artifact_id = :a AND number = 2", a=aid)
    spent = {"over": False}

    def get(key):
        if key == failing:
            spent["over"] = True
            raise RuntimeError("store is down")
        return real_get(key)

    class _Clock:
        @staticmethod
        def monotonic():
            return 10_000.0 if spent["over"] else 0.0

    scheduled: list = []
    monkeypatch.setattr(store, "get_bytes", get)
    monkeypatch.setattr(revision_links, "time", _Clock)
    monkeypatch.setattr(
        revision_links, "enqueue_backfill", lambda *, continuation=False, run_at=None: scheduled.append(run_at)
    )
    result = revision_links.run_backfill(_service())
    assert result["scanned"] == 0 and result["failed"] == 1
    assert _sql(
        "SELECT done, unreadable FROM artifact_revision_link_scans WHERE page_id = :h AND revision = 2", h=home
    ) == [{"done": True, "unreadable": True}]
    assert scheduled == [None]


def test_nothing_is_parsed_or_recorded_while_the_switch_is_off_and_the_backfill_fills_in_later(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch, False)
    from src.artifacts import page_links, revision_links

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]

    real = page_links.extract_bounded
    armed = {"on": True}

    def broken(*args, **kwargs):
        if armed["on"]:
            raise RuntimeError("the parser must not run")
        return real(*args, **kwargs)

    monkeypatch.setattr(page_links, "extract_bounded", broken)
    _publish(c, tok, aid, f"# Plan {_link('home')}", 1)
    assert _one("SELECT count(*) FROM artifact_revision_link_scans WHERE artifact_id = :a", a=aid) == 0
    assert revision_links.run_backfill(_service())["scanned"] == 0

    armed["on"] = False
    _knowledge(monkeypatch, True)
    assert revision_links.run_backfill(_service())["scanned"] == 2
    assert _one("SELECT count(*) FROM artifact_revision_links WHERE artifact_id = :a", a=aid) == 1


def test_the_extraction_of_a_huge_source_is_bounded_and_keeps_only_the_cap(state_backend, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import revision_links

    monkeypatch.setattr(revision_links, "max_links", lambda: 500)
    source = "\n\n".join(f"[x](agnes-page:ap_{i:032x})" for i in range(64000))
    found = revision_links.prepare(source.encode())
    assert len(found.targets) == 500 and found.truncation == "links"
    assert found.targets[0] == f"ap_{0:032x}"


def test_a_truncated_tail_never_invents_links_from_an_unclosed_code_span(state_backend, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import revision_links

    source = "`  [x](agnes-page:home) " + "a " * 260000 + "`"
    found = revision_links.prepare(source.encode())
    assert found.targets == () and found.truncation == "budget"


def test_a_backfill_cannot_recreate_the_links_of_a_home_revision_deleted_after_its_blob_was_read(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import revision_links

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    one = _page(c, tok, aid, "One", "# One")
    _publish(c, tok, aid, f"# Plan {_link(one)}", 1)
    _sql("DELETE FROM artifact_revision_link_scans WHERE artifact_id = :a", a=aid)

    store = _service().store
    real_get = store.get_bytes
    key = _one("SELECT source_key FROM artifact_versions WHERE artifact_id = :a AND number = 1", a=aid)

    def deleting(requested):
        data = real_get(requested)
        if requested == key:
            service = _service()
            with service.repo.engine.begin() as conn:
                service.repo.delete_version(conn, aid, 1)
        return data

    monkeypatch.setattr(store, "get_bytes", deleting)
    revision_links.run_backfill(_service())
    assert (
        _one("SELECT count(*) FROM artifact_revision_link_scans WHERE page_id = :h AND revision = 1", h=_home_id(aid))
        == 0
    )
    assert (
        _one("SELECT count(*) FROM artifact_revision_links WHERE page_id = :h AND revision = 1", h=_home_id(aid)) == 0
    )


def _gated_upload(monkeypatch, marker: str):
    from src.artifacts.service import ArtifactsService

    entered, release = threading.Event(), threading.Event()
    real = ArtifactsService._upload_version_blobs

    def gated(self, **kwargs):
        if marker in kwargs["source_key"]:
            entered.set()
            assert release.wait(60)
        return real(self, **kwargs)

    monkeypatch.setattr(ArtifactsService, "_upload_version_blobs", gated)
    return entered, release


def _contend(entered, release, artifact_id: str, touch_sql: str, params: dict) -> None:
    from src.db_pg import get_engine

    assert entered.wait(60)
    with get_engine().begin() as holder:
        holder.execute(sa.text("SELECT 1 FROM artifacts WHERE id = :a FOR UPDATE"), {"a": artifact_id})
        release.set()
        time.sleep(1.5)
        holder.execute(sa.text(touch_sql), params)


def test_real_publishes_take_the_artifact_lock_before_the_version_and_page_rows(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.pages import ArtifactPagesService

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    page = _page(c, tok, aid, "One", "# One")
    results: list = []

    def run(fn) -> threading.Thread:
        def target():
            try:
                results.append(fn())
            except BaseException as exc:
                results.append(exc)

        worker = threading.Thread(target=target)
        worker.start()
        return worker

    entered, release = _gated_upload(monkeypatch, "/v2/")
    worker = run(
        lambda: _service().submit_version(
            actor=OWNER,
            artifact_id=aid,
            content={"markdown": "# Plan 2"},
            keywords=["lock"],
            title=None,
            note=None,
            base_version=1,
            design_system_ref=None,
            publish_token=None,
        )
    )
    _contend(
        entered,
        release,
        aid,
        "UPDATE artifact_versions SET note = 'touched' WHERE artifact_id = :a AND number = 2",
        {"a": aid},
    )
    worker.join(60)
    assert not worker.is_alive() and not isinstance(results[-1], BaseException), results

    entered, release = _gated_upload(monkeypatch, f"{page}/v2/")
    worker = run(
        lambda: ArtifactPagesService(_service()).publish(
            actor=OWNER, artifact_id=aid, page_id=page, markdown="two", base_version=1
        )
    )
    _contend(
        entered,
        release,
        aid,
        "UPDATE artifact_page_versions SET note = 'touched' WHERE page_id = :p AND number = 2",
        {"p": page},
    )
    worker.join(60)
    assert not worker.is_alive() and not isinstance(results[-1], BaseException), results
    assert _one("SELECT head_version FROM artifact_pages WHERE id = :p", p=page) == 2


def test_an_import_finalizes_its_page_revisions_without_deadlocking_against_an_artifact_lock(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.transfer_import import run_import
    from tests.db_pg.test_artifact_import_pg import _post

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    page = _page(c, tok, aid, "One", "# One")
    _publish(c, tok, aid, f"# Plan {_link(page)}", 1)
    archive = _export(c, tok, aid)
    accepted = _post(c, tok, archive)
    assert accepted.status_code == 202, accepted.text
    copy = accepted.json()["artifact_id"]

    entered, release = _gated_upload(monkeypatch, "/pages/")
    results: list = []

    def target():
        try:
            results.append(run_import(copy))
        except BaseException as exc:
            results.append(exc)

    worker = threading.Thread(target=target)
    worker.start()
    _contend(
        entered,
        release,
        copy,
        "UPDATE artifact_page_versions SET note = 'touched' "
        "WHERE page_id IN (SELECT id FROM artifact_pages WHERE artifact_id = :a)",
        {"a": copy},
    )
    worker.join(120)
    assert not worker.is_alive() and results and results[-1]["status"] == "complete", results
    assert _one("SELECT count(*) FROM artifact_revision_link_scans WHERE artifact_id = :a", a=copy) == 3


def _blocked_on_a_lock(engine, seconds=10.0) -> bool:
    give_up = time.monotonic() + seconds
    while time.monotonic() < give_up:
        with engine.connect() as conn:
            if conn.execute(
                sa.text("SELECT 1 FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()")
            ).first():
                return True
        time.sleep(0.05)
    return False


def test_recording_links_takes_the_artifact_lock_before_any_page_lock(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.db_pg import get_engine
    from src.repositories import artifact_revision_links_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    page = _page(c, tok, aid, "One", "# One")
    engine = get_engine()
    done: list[object] = []
    errors: list[BaseException] = []

    def record() -> None:
        try:
            with engine.begin() as conn:
                done.append(artifact_revision_links_repo().record(conn, aid, page, 1, ["home"]))
        except BaseException as exc:
            errors.append(exc)

    _sql("DELETE FROM artifact_revision_link_scans WHERE artifact_id = :a", a=aid)
    with engine.begin() as holder:
        holder.execute(sa.text("SELECT 1 FROM artifacts WHERE id = :a FOR UPDATE"), {"a": aid})
        worker = threading.Thread(target=record)
        worker.start()
        assert _blocked_on_a_lock(engine) and worker.is_alive()
        holder.execute(sa.text("UPDATE artifact_pages SET trashed_at = now() WHERE id = :p"), {"p": page})
    worker.join(30)
    assert not errors and done == [True]


def test_the_links_route_has_a_stable_shape(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    target = _page(c, tok, aid, "Target", "# Target")
    source = _page(c, tok, aid, "Source", f"to {_link(target)}")
    body = _links(c, tok, aid, source).json()
    assert set(body) == {
        "artifact_id",
        "page_id",
        "canonical_id",
        "kind",
        "revision",
        "complete",
        "indexing",
        "truncated",
        "truncation",
        "outgoing",
        "backlinks",
    }
    assert set(body["outgoing"][0]) == {"target", "state", "page_id", "canonical_id", "kind", "title", "reader_url"}
    back = _links(c, tok, aid, target).json()["backlinks"][0]
    assert set(back) == {"page_id", "canonical_id", "kind", "title", "revision", "reader_url"}
    assert back["page_id"] == source and back["revision"] == 1


def test_the_mcp_tool_returns_the_links_route_as_untrusted_data(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import asyncio

    import httpx

    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http
    from app.api.mcp import foundation_tools

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    target = _page(c, tok, aid, "Target", "# Target")
    source = _page(c, tok, aid, "Source", f"to {_link(target)}")
    expected = _links(c, tok, aid, target).json()

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, **kwargs):
            assert url.endswith(f"/api/artifacts/{aid}/pages/{target}/links")
            return httpx.Response(200, json=expected, request=httpx.Request("GET", url))

    monkeypatch.setattr(foundation_tools, "_self_call_client", lambda: _Client())
    reset = mcp_http._current_token.set("test-token")
    try:
        result = asyncio.run(mcp_http.mcp.call_tool("artifact_page_links", {"artifact_id": aid, "page_id": target}))
    finally:
        mcp_http._current_token.reset(reset)
    text = str(result)
    assert source in text and "untrusted" in text
