from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from src.artifacts.errors import InvalidState, NotFound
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
OWNER = {"id": "analyst1"}


def _home_id(artifact_id: str) -> str:
    return "ap_" + hashlib.md5(f"home:{artifact_id}".encode()).hexdigest()


def _setup(c, tok, home_versions: int = 1, page_versions: int = 3) -> tuple[str, str]:
    aid = c.post("/api/artifacts", json={"markdown": "# Plan\n\nHome alpha beta."}, headers=tok).json()["id"]
    for n in range(2, home_versions + 1):
        r = c.post(
            f"/api/artifacts/{aid}/versions",
            json={"markdown": f"# Plan\n\nHome alpha beta {n}.", "base_version": n - 1},
            headers=tok,
        )
        assert r.status_code == 201, r.text
    page = c.post(
        f"/api/artifacts/{aid}/pages", json={"title": "Notes", "markdown": "Alpha bravo charlie"}, headers=tok
    ).json()["id"]
    words = ["delta", "echo", "foxtrot"]
    for n in range(2, page_versions + 1):
        r = c.post(
            f"/api/artifacts/{aid}/pages/{page}/versions",
            json={"markdown": f"Alpha bravo {words[n - 2]}", "base_version": n - 1},
            headers=tok,
        )
        assert r.status_code == 201, r.text
    return aid, page


def _comment(c, tok, aid, **body):
    return c.post(f"/api/artifacts/{aid}/comments", json={"body": "note", **body}, headers=tok)


def test_a_page_comment_lands_on_the_page_revision_and_never_on_the_home_one(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok)

    made = _comment(c, tok, aid, page_id=page, version=3, selector={"exact": "bravo", "prefix": "Alpha "})
    assert made.status_code == 201, made.text
    thread = made.json()
    assert (thread["page_id"], thread["page_canonical_id"], thread["version_number"]) == (page, page, 3)
    assert f"/pages/{page}" in thread["url"]

    home = c.get(f"/api/artifacts/{aid}/comments", headers=tok).json()
    assert home["data"] == [] and home["counts"] == {"open": 0, "addressed": 0, "dismissed": 0}
    on_page = c.get(f"/api/artifacts/{aid}/comments", params={"page_id": page}, headers=tok).json()
    assert [t["id"] for t in on_page["data"]] == [thread["id"]] and on_page["counts"]["open"] == 1

    missing = _comment(c, tok, aid, version=3)
    assert missing.status_code == 404
    assert (
        _one(
            "SELECT count(*) FROM artifact_comment_threads WHERE artifact_id = :id AND page_id = :h",
            id=aid,
            h=_home_id(aid),
        )
        == 0
    )

    canonical = _comment(c, tok, aid, page_id=_home_id(aid))
    assert canonical.status_code == 201 and canonical.json()["page_id"] == "home"
    assert canonical.json()["version_number"] == 1

    assert _service().list_comments(actor=OWNER, artifact_id=aid, all_pages=True)["counts"]["open"] == 2
    bundle = c.get(f"/api/artifacts/{aid}/knowledge", headers=tok).json()
    assert {t["page_id"] for t in bundle["comments"]["open"]} == {page, "home"}


def test_addressing_a_page_thread_validates_against_the_page_and_counts_follow_the_page(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok)
    first = _comment(c, tok, aid, page_id=page, version=2).json()
    second = _comment(c, tok, aid, page_id=page).json()
    assert second["version_number"] == 3

    url = f"/api/artifacts/{aid}/comments/{first['id']}"
    assert c.patch(url, json={"status": "addressed", "addressed_in_version": 9}, headers=tok).status_code == 404
    ok = c.patch(url, json={"status": "addressed", "addressed_in_version": 3}, headers=tok)
    assert ok.status_code == 200 and ok.json()["addressed_in_version"] == 3
    assert (
        c.patch(f"/api/artifacts/{aid}/comments/{second['id']}", json={"status": "dismissed"}, headers=tok).status_code
        == 200
    )

    listed = c.get(f"/api/artifacts/{aid}/comments", params={"page_id": page}, headers=tok).json()
    assert len(listed["data"]) == 2 and sum(listed["counts"].values()) == 2
    assert listed["counts"] == {"open": 0, "addressed": 1, "dismissed": 1}
    home = c.get(f"/api/artifacts/{aid}/comments", headers=tok).json()
    assert sum(home["counts"].values()) == 0


def test_a_retried_create_makes_a_second_thread_on_the_same_page_and_never_on_home(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok)
    ids = {_comment(c, tok, aid, page_id=page).json()["id"] for _ in range(2)}
    assert len(ids) == 2
    rows = _sql("SELECT page_id FROM artifact_comment_threads WHERE artifact_id = :id", id=aid)
    assert {r["page_id"] for r in rows} == {page} and len(rows) == 2


def test_a_status_change_on_a_home_thread_answers_in_the_shape_of_the_comment_list(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _page = _setup(c, tok)
    made = _comment(c, tok, aid, version=1)
    assert made.status_code == 201, made.text

    patched = c.patch(
        f"/api/artifacts/{aid}/comments/{made.json()['id']}",
        json={"status": "addressed", "addressed_in_version": 1},
        headers=tok,
    )
    assert patched.status_code == 200, patched.text
    listed = c.get(f"/api/artifacts/{aid}/comments", headers=tok).json()["data"][0]
    body = patched.json()
    assert (body["page_id"], body["page_canonical_id"]) == ("home", _home_id(aid))
    assert body["author_name"] == listed["author_name"] != "a reader"


def test_an_empty_page_is_refused_and_an_omitted_one_means_home(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok)
    refused = _comment(c, tok, aid, page_id="")
    assert refused.status_code == 400 and refused.json()["detail"]["error"] == "invalid_content"
    assert _comment(c, tok, aid, page_id="  ").status_code == 400
    assert _comment(c, tok, aid, page_id="ap_nope").status_code == 404
    other = c.post("/api/artifacts", json={"markdown": "# Other"}, headers=tok).json()["id"]
    assert _comment(c, tok, other, page_id=page).status_code == 404
    assert _comment(c, tok, aid).json()["page_id"] == "home"


def test_a_thread_keeps_its_page_revision_and_anchor_but_other_updates_pass(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok)
    thread = _comment(c, tok, aid, page_id=page, version=2, selector={"exact": "bravo"}).json()
    for change in ("version_number = 3", "page_id = :home", "selector = NULL", "artifact_id = 'x'"):
        with pytest.raises(DBAPIError):
            _sql(f"UPDATE artifact_comment_threads SET {change} WHERE id = :id", id=thread["id"], home=_home_id(aid))
    _sql(
        "UPDATE artifact_comment_threads SET version_number = version_number, page_id = page_id WHERE id = :id",
        id=thread["id"],
    )
    _sql("UPDATE artifact_comment_threads SET status = 'dismissed' WHERE id = :id", id=thread["id"])
    assert _one("SELECT status FROM artifact_comment_threads WHERE id = :id", id=thread["id"]) == "dismissed"


def test_decisions_keep_their_target_meaning_and_stay_editable(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok)
    url = f"/api/artifacts/{aid}/decisions"

    def add(**body):
        return c.post(url, json={"title": "D", **body}, headers=tok)

    wide = add().json()
    assert wide["page_id"] is None and wide["version_number"] is None
    assert _one("SELECT page_id FROM artifact_decisions WHERE id = :id", id=wide["id"]) is None
    home_rev = add(version_number=1).json()
    assert (home_rev["page_id"], home_rev["version_number"]) == ("home", 1)
    on_page = add(page_id=page, version_number=3).json()
    assert (on_page["page_id"], on_page["version_number"]) == (page, 3)
    page_only = add(page_id=page).json()
    assert (page_only["page_id"], page_only["version_number"]) == (page, None)
    for bad in ({"page_id": page, "version_number": 4}, {"version_number": 3}, {"page_id": ""}):
        refused = add(**bad)
        assert refused.status_code == 400 and refused.json()["detail"]["error"] == "invalid_content", bad

    moved = c.patch(f"{url}/{page_only['id']}", json={"version_number": 2}, headers=tok)
    assert moved.status_code == 200 and (moved.json()["page_id"], moved.json()["version_number"]) == (page, 2)
    cleared = c.patch(f"{url}/{home_rev['id']}", json={"version_number": None}, headers=tok)
    assert cleared.status_code == 200 and (cleared.json()["page_id"], cleared.json()["version_number"]) == (
        "home",
        None,
    )
    explicit = c.patch(f"{url}/{wide['id']}", json={"page_id": "home"}, headers=tok)
    assert explicit.status_code == 200 and (explicit.json()["page_id"], explicit.json()["version_number"]) == (
        "home",
        None,
    )
    assert c.patch(f"{url}/{wide['id']}", json={"title": "Renamed"}, headers=tok).json()["page_id"] == "home"


def test_deleting_a_home_revision_clears_only_home_decisions(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, home_versions=3, page_versions=2)
    url = f"/api/artifacts/{aid}/decisions"
    home = c.post(url, json={"title": "H", "version_number": 2}, headers=tok).json()
    paged = c.post(url, json={"title": "P", "page_id": page, "version_number": 2}, headers=tok).json()
    assert c.delete(f"/api/artifacts/{aid}/versions/2", headers=tok).status_code == 204
    rows = {
        r["id"]: r
        for r in _sql("SELECT id, page_id, version_number FROM artifact_decisions WHERE artifact_id = :id", id=aid)
    }
    assert rows[home["id"]]["version_number"] is None
    assert (rows[paged["id"]]["page_id"], rows[paged["id"]]["version_number"]) == (page, 2)


def test_page_surfaces_answer_as_before_while_the_switch_is_off(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok)
    thread = _comment(c, tok, aid, page_id=page).json()
    _knowledge(monkeypatch, False)

    for call in (
        lambda: _comment(c, tok, aid, page_id=page),
        lambda: _comment(c, tok, aid, page_id=_home_id(aid)),
        lambda: c.get(f"/api/artifacts/{aid}/comments", params={"page_id": page}, headers=tok),
        lambda: c.post(f"/api/artifacts/{aid}/decisions", json={"title": "D", "page_id": page}, headers=tok),
    ):
        refused = call()
        assert refused.status_code == 404
        assert refused.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"
    assert c.get(f"/api/artifacts/{aid}/comments/{thread['id']}", headers=tok).status_code == 404
    assert (
        c.post(f"/api/artifacts/{aid}/comments/{thread['id']}/replies", json={"body": "x"}, headers=tok).status_code
        == 404
    )
    home = _comment(c, tok, aid, page_id="home")
    assert home.status_code == 201 and home.json()["page_id"] == "home"
    assert [t["id"] for t in c.get(f"/api/artifacts/{aid}/comments", headers=tok).json()["data"]] == [home.json()["id"]]


def test_a_reader_whose_access_was_removed_cannot_comment_on_a_page(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from tests.db_pg.test_artifacts_api_pg import _shared_with_reader

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub, reader = _shared_with_reader(c, owner, "# Q3\n\nIntro.")
    aid = pub["id"]
    page = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Notes", "markdown": "More"}, headers=owner).json()[
        "id"
    ]
    listed = c.get(f"/api/artifacts/{aid}/comments", params={"page_id": page}, headers=reader)
    assert listed.status_code == 200
    _sql("DELETE FROM artifact_user_grants WHERE artifact_id = :id AND user_id = 'reader1'", id=aid)
    assert _comment(c, reader, aid, page_id=page).status_code == 404
    assert c.get(f"/api/artifacts/{aid}/comments", params={"page_id": page}, headers=reader).status_code == 404


def test_a_comment_cannot_land_on_a_revision_deleted_after_its_check(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _page = _setup(c, tok, home_versions=3)
    svc = _service()
    real = svc.comments.create_thread

    def deleted_first(**kwargs):
        svc.delete_live_version(actor=OWNER, artifact_id=aid, number=2)
        return real(**kwargs)

    monkeypatch.setattr(svc.comments, "create_thread", deleted_first)
    with pytest.raises(NotFound):
        svc.create_comment(actor=OWNER, artifact_id=aid, body="late", version_number=2)
    assert _one("SELECT count(*) FROM artifact_comment_threads WHERE artifact_id = :id", id=aid) == 0
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :id AND number = 2", id=aid) == 0


def test_a_version_cannot_be_deleted_under_a_comment_created_after_its_check(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _page = _setup(c, tok, home_versions=3)
    svc = _service()
    thread = svc.create_comment(
        actor=OWNER, artifact_id=aid, body="quote", version_number=2, selector={"exact": "alpha"}
    )
    real = svc.comments.count_threads_referencing
    calls = {"n": 0}

    def blind_first(*args, **kwargs):
        calls["n"] += 1
        return 0 if calls["n"] == 1 else real(*args, **kwargs)

    monkeypatch.setattr(svc.comments, "count_threads_referencing", blind_first)
    with pytest.raises(InvalidState):
        svc.delete_live_version(actor=OWNER, artifact_id=aid, number=2)
    assert calls["n"] == 2
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :id AND number = 2", id=aid) == 1
    assert svc.comments.get_thread(thread["id"]) is not None


def test_a_comment_cannot_land_on_a_page_trashed_after_its_check(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok)
    svc = _service()
    real = svc.comments.create_thread

    def trashed_first(**kwargs):
        assert c.delete(f"/api/artifacts/{aid}/pages/{page}", headers=tok).status_code == 204
        return real(**kwargs)

    monkeypatch.setattr(svc.comments, "create_thread", trashed_first)
    with pytest.raises(NotFound):
        svc.create_comment(actor=OWNER, artifact_id=aid, body="late", page_id=page)
    assert _one("SELECT count(*) FROM artifact_comment_threads WHERE artifact_id = :id", id=aid) == 0


def test_page_comments_and_decisions_survive_an_export_and_import(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, page_versions=2)
    thread = _comment(c, tok, aid, page_id=page, version=2, selector={"exact": "bravo"}).json()
    assert (
        c.patch(
            f"/api/artifacts/{aid}/comments/{thread['id']}",
            json={"status": "addressed", "addressed_in_version": 2},
            headers=tok,
        ).status_code
        == 200
    )
    home_thread = _comment(c, tok, aid).json()
    url = f"/api/artifacts/{aid}/decisions"
    for body in (
        {"title": "wide"},
        {"title": "paged", "page_id": page, "version_number": 2},
        {"title": "page only", "page_id": page},
        {"title": "home only", "page_id": "home"},
        {"title": "home rev", "version_number": 1, "source_thread_ids": [thread["id"], home_thread["id"]]},
    ):
        assert c.post(url, json=body, headers=tok).status_code == 201

    new = _import_now(c, tok, _export(c, tok, aid))
    new_page = _one("SELECT id FROM artifact_pages WHERE artifact_id = :id AND kind = 'page'", id=new)
    assert new_page != page
    threads = {
        t["imported_original_id"]: t
        for t in _sql("SELECT * FROM artifact_comment_threads WHERE artifact_id = :id", id=new)
    }
    assert (threads[thread["id"]]["page_id"], threads[thread["id"]]["version_number"]) == (new_page, 2)
    assert threads[thread["id"]]["status"] == "addressed" and threads[thread["id"]]["addressed_in_version"] == 2
    assert threads[home_thread["id"]]["page_id"] == _home_id(new)
    decisions = {d["title"]: d for d in _sql("SELECT * FROM artifact_decisions WHERE artifact_id = :id", id=new)}
    assert (decisions["wide"]["page_id"], decisions["wide"]["version_number"]) == (None, None)
    assert (decisions["paged"]["page_id"], decisions["paged"]["version_number"]) == (new_page, 2)
    assert (decisions["page only"]["page_id"], decisions["page only"]["version_number"]) == (new_page, None)
    assert (decisions["home only"]["page_id"], decisions["home only"]["version_number"]) == (_home_id(new), None)
    assert (decisions["home rev"]["page_id"], decisions["home rev"]["version_number"]) == (_home_id(new), 1)

    again = _import_now(c, tok, _export(c, tok, new))
    assert (
        _one(
            "SELECT count(*) FROM artifact_comment_threads WHERE artifact_id = :id AND page_id <> :h",
            id=again,
            h=_home_id(again),
        )
        == 1
    )
    assert _one("SELECT count(*) FROM artifact_decisions WHERE artifact_id = :id AND page_id IS NULL", id=again) == 1


def test_deleting_an_artifact_removes_its_page_comments_and_decisions(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok)
    _comment(c, tok, aid, page_id=page)
    c.post(f"/api/artifacts/{aid}/decisions", json={"title": "D", "page_id": page, "version_number": 1}, headers=tok)
    _sql("DELETE FROM artifacts WHERE id = :id", id=aid)
    for table in ("artifact_comment_threads", "artifact_decisions", "artifact_pages"):
        assert _one(f"SELECT count(*) FROM {table} WHERE artifact_id = :id", id=aid) == 0


_PREV = "0483_artifact_page_aliases"
_THIS = "0484_artifact_page_comments"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_the_migration_backfills_home_keeps_wide_decisions_null_and_refuses_a_lossy_downgrade(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'a@example.com')"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, visibility, instance_audience, reader_menu) "
                "VALUES ('a1', 'a1', 'u1', 't', 'instance', 'shared', true)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_comment_threads (id, artifact_id, version_number, body) VALUES ('t1', 'a1', 1, 'b')"
            )
        )
        for did, version in (("wide", None), ("rev", 1)):
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_decisions (id, artifact_id, title, outcome, decided_at, version_number) "
                    "VALUES (:id, 'a1', 'D', 'accepted', now(), :v)"
                ),
                {"id": did, "v": version},
            )
    command.upgrade(cfg, _THIS)
    home = _home_id("a1")
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT page_id FROM artifact_comment_threads WHERE id = 't1'")).scalar() == home
        decisions = dict(conn.execute(sa.text("SELECT id, page_id FROM artifact_decisions")).all())
    assert decisions == {"wide": None, "rev": home}
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_comment_threads (id, artifact_id, version_number, body) VALUES ('t2', 'a1', 1, 'b')"
            )
        )
        assert conn.execute(sa.text("SELECT page_id FROM artifact_comment_threads WHERE id = 't2'")).scalar() == home
        conn.execute(sa.text("DELETE FROM artifact_comment_threads WHERE id = 't2'"))

    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifact_decisions SET page_id = :h WHERE id = 'wide'"), {"h": home})
    with pytest.raises(RuntimeError, match="refusing to downgrade"):
        command.downgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifact_decisions SET page_id = NULL WHERE id = 'wide'"))
        conn.execute(
            sa.text(
                "INSERT INTO artifact_pages (id, artifact_id, title, head_version, latest_version) "
                "VALUES ('ap_real', 'a1', 'P', 1, 1)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_comment_threads (id, artifact_id, page_id, version_number, body) "
                "VALUES ('t3', 'a1', 'ap_real', 1, 'b')"
            )
        )
    with pytest.raises(RuntimeError, match="refusing to downgrade"):
        command.downgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_comment_threads WHERE id = 't3'"))
    command.downgrade(cfg, _PREV)
    columns = {c["name"] for c in sa.inspect(pg_engine).get_columns("artifact_comment_threads")}
    assert "page_id" not in columns
    command.upgrade(cfg, _THIS)


def test_clearing_a_decision_page_clears_the_target_and_never_falls_back_to_home(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, home_versions=2, page_versions=2)
    url = f"/api/artifacts/{aid}/decisions"
    made = c.post(url, json={"title": "D", "page_id": page, "version_number": 2}, headers=tok).json()
    cleared = c.patch(f"{url}/{made['id']}", json={"page_id": None}, headers=tok)
    assert cleared.status_code == 200
    assert (cleared.json()["page_id"], cleared.json()["version_number"]) == (None, None)
    assert _sql("SELECT page_id, version_number FROM artifact_decisions WHERE id = :id", id=made["id"]) == [
        {"page_id": None, "version_number": None}
    ]
    again = c.post(url, json={"title": "E", "page_id": page, "version_number": 2}, headers=tok).json()
    home = c.patch(f"{url}/{again['id']}", json={"page_id": None, "version_number": 2}, headers=tok)
    assert home.status_code == 200 and (home.json()["page_id"], home.json()["version_number"]) == ("home", 2)


def test_a_page_decision_is_neither_shown_nor_edited_on_its_page_while_the_switch_is_off(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok)
    url = f"/api/artifacts/{aid}/decisions"
    made = c.post(url, json={"title": "D", "page_id": page, "version_number": 2}, headers=tok).json()
    _knowledge(monkeypatch, False)
    shown = c.get(f"{url}/{made['id']}", headers=tok).json()
    assert (shown["page_id"], shown["version_number"]) == (None, None)
    assert c.get(url, headers=tok).json()["data"][0]["page_id"] is None
    refused = c.patch(f"{url}/{made['id']}", json={"version_number": 1}, headers=tok)
    assert refused.status_code == 404 and refused.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"
    assert c.patch(f"{url}/{made['id']}", json={"title": "Renamed"}, headers=tok).status_code == 200
    assert _sql("SELECT page_id, version_number FROM artifact_decisions WHERE id = :id", id=made["id"])[0] == {
        "page_id": page,
        "version_number": 2,
    }


def test_comments_of_a_trashed_page_are_hidden_from_readers_and_kept_for_editors(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from tests.db_pg.test_artifacts_api_pg import _shared_with_reader

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub, reader = _shared_with_reader(c, owner, "# Q3\n\nIntro.")
    aid = pub["id"]
    page = c.post(
        f"/api/artifacts/{aid}/pages", json={"title": "Notes", "markdown": "More text"}, headers=owner
    ).json()["id"]
    made = _comment(c, owner, aid, page_id=page, selector={"exact": "More"}, version=1)
    assert made.status_code == 201, made.text
    thread = made.json()
    assert c.delete(f"/api/artifacts/{aid}/pages/{page}", headers=owner).status_code == 204

    assert c.get(f"/api/artifacts/{aid}/comments", params={"page_id": page}, headers=reader).status_code == 404
    assert c.get(f"/api/artifacts/{aid}/comments/{thread['id']}", headers=reader).status_code == 404
    assert (
        c.post(f"/api/artifacts/{aid}/comments/{thread['id']}/replies", json={"body": "x"}, headers=reader).status_code
        == 404
    )
    seen = c.get(f"/api/artifacts/{aid}/comments", params={"page_id": page}, headers=owner)
    assert seen.status_code == 200 and len(seen.json()["data"]) == 1
    bundle = c.get(f"/api/artifacts/{aid}/knowledge", headers=owner).json()
    assert bundle["comments"]["open"] == []


def test_decision_citations_hide_threads_of_trashed_pages_and_of_pages_while_the_switch_is_off(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from tests.db_pg.test_artifacts_api_pg import _shared_with_reader

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub, reader = _shared_with_reader(c, owner, "# Q3\n\nIntro.")
    aid = pub["id"]
    page = c.post(
        f"/api/artifacts/{aid}/pages", json={"title": "Notes", "markdown": "More text"}, headers=owner
    ).json()["id"]
    made = _comment(c, owner, aid, page_id=page, selector={"exact": "More"}, version=1)
    assert made.status_code == 201, made.text
    url = f"/api/artifacts/{aid}/decisions"
    decision = c.post(url, json={"title": "D", "source_thread_ids": [made.json()["id"]]}, headers=owner).json()

    def sources(headers):
        return c.get(f"{url}/{decision['id']}", headers=headers).json()["source_threads"]

    assert sources(owner)[0]["available"] is True and sources(reader)[0]["available"] is True
    assert c.delete(f"/api/artifacts/{aid}/pages/{page}", headers=owner).status_code == 204
    assert sources(reader) == [{"available": False}]
    assert sources(owner)[0]["available"] is True
    assert c.post(f"/api/artifacts/{aid}/pages/{page}/restore", headers=owner).status_code == 204
    _knowledge(monkeypatch, False)
    assert sources(owner) == [{"available": False}] and sources(reader) == [{"available": False}]


def test_a_status_change_holds_the_artifact_lock_so_a_version_delete_waits_for_it(
    state_backend, seeded_app_both, monkeypatch
):
    import threading

    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _page = _setup(c, tok, home_versions=3)
    svc = _service()
    thread = svc.create_comment(actor=OWNER, artifact_id=aid, body="q", version_number=2, selector={"exact": "alpha"})
    svc.set_comment_status(actor=OWNER, artifact_id=aid, thread_id=thread["id"], status="dismissed")
    original = svc._status_guard
    seen: dict = {}

    def guarded(*args, **kwargs):
        inner = original(*args, **kwargs)

        def run(conn):
            inner(conn)

            def delete():
                try:
                    svc.delete_live_version(actor=OWNER, artifact_id=aid, number=2)
                except Exception as exc:
                    seen["error"] = exc

            seen["thread"] = threading.Thread(target=delete)
            seen["thread"].start()
            seen["thread"].join(1.5)
            seen["waited"] = seen["thread"].is_alive()

        return run

    monkeypatch.setattr(svc, "_status_guard", guarded)
    svc.set_comment_status(actor=OWNER, artifact_id=aid, thread_id=thread["id"], status="open")
    seen["thread"].join(15)
    assert seen["waited"] is True
    assert isinstance(seen.get("error"), InvalidState)
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :id AND number = 2", id=aid) == 1
    assert svc.comments.get_thread(thread["id"])["status"] == "open"


def test_reopening_or_addressing_cannot_outlive_the_revision_it_needs(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _page = _setup(c, tok, home_versions=3)
    svc = _service()
    thread = svc.create_comment(actor=OWNER, artifact_id=aid, body="q", version_number=2, selector={"exact": "alpha"})
    svc.set_comment_status(actor=OWNER, artifact_id=aid, thread_id=thread["id"], status="dismissed")
    svc.delete_live_version(actor=OWNER, artifact_id=aid, number=2)
    with pytest.raises(InvalidState):
        svc.set_comment_status(actor=OWNER, artifact_id=aid, thread_id=thread["id"], status="open")
    assert svc.comments.get_thread(thread["id"])["status"] == "dismissed"
    other = svc.create_comment(actor=OWNER, artifact_id=aid, body="d", version_number=3)
    real = svc.comments.set_status

    def deleted_first(*args, **kwargs):
        svc.delete_live_version(actor=OWNER, artifact_id=aid, number=1)
        return real(*args, **kwargs)

    monkeypatch.setattr(svc.comments, "set_status", deleted_first)
    with pytest.raises(NotFound):
        svc.set_comment_status(
            actor=OWNER, artifact_id=aid, thread_id=other["id"], status="addressed", addressed_in_version=1
        )
    assert svc.comments.get_thread(other["id"])["status"] == "open"


def test_comment_counts_match_the_comment_list_for_every_caller_and_page_scope(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from datetime import UTC, datetime, timedelta

    from src.artifacts.guests import GuestPrincipal
    from tests.db_pg.test_artifacts_api_pg import _shared_with_reader

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub, reader = _shared_with_reader(c, owner, "# Q3\n\nIntro.")
    aid = pub["id"]
    shown = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Shown", "markdown": "Shown"}, headers=owner).json()[
        "id"
    ]
    gone = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Gone", "markdown": "Gone"}, headers=owner).json()["id"]
    for tok, page in ((owner, None), (owner, shown), (owner, gone), (reader, None), (reader, shown), (reader, gone)):
        made = _comment(c, tok, aid, **({} if page is None else {"page_id": page}))
        assert made.status_code == 201, made.text
    dismissed = _comment(c, owner, aid).json()["id"]
    assert (
        c.patch(f"/api/artifacts/{aid}/comments/{dismissed}", json={"status": "dismissed"}, headers=owner).status_code
        == 200
    )
    _sql(
        "INSERT INTO artifact_guests (id, artifact_id, email_canonical, display_name, level, expires_at) "
        "VALUES ('g1', :id, 'guest@example.com', 'Guest', 'contribute', now() + interval '1 day')",
        id=aid,
    )
    for page in (None, shown):
        moved = _comment(c, owner, aid, **({} if page is None else {"page_id": page})).json()["id"]
        _sql(
            "UPDATE artifact_comment_threads SET author_user_id = NULL, author_guest_id = 'g1' WHERE id = :id",
            id=moved,
        )
    assert c.delete(f"/api/artifacts/{aid}/pages/{gone}", headers=owner).status_code == 204

    guest = GuestPrincipal(
        guest_id="g1",
        artifact_id=aid,
        email="guest@example.com",
        display_name="Guest",
        level="contribute",
        expires_at=datetime.now(UTC) + timedelta(days=1),
        session_id="s1",
        generation=1,
    )
    actors = {
        "owner": OWNER,
        "reader": {"id": "reader1"},
        "guest": {"guest": guest, "level": "contribute"},
        "anonymous": {},
    }
    svc = _service()
    seen: dict[tuple[bool, str, str], int] = {}
    for visible in (True, False):
        _sql("UPDATE artifacts SET comments_visible = :v WHERE id = :id", v=visible, id=aid)
        for name, actor in actors.items():
            for label, scope in (("all", {"all_pages": True}), ("home", {}), ("shown", {"page_id": shown})):
                counts = svc.comment_counts(actor=actor, artifact_id=aid, **scope)
                assert counts == svc.list_comments(actor=actor, artifact_id=aid, **scope)["counts"], (visible, name)
                seen[(visible, name, label)] = counts["open"]
            if name in ("reader", "guest"):
                with pytest.raises(NotFound):
                    svc.comment_counts(actor=actor, artifact_id=aid, page_id=gone)
                with pytest.raises(NotFound):
                    svc.list_comments(actor=actor, artifact_id=aid, page_id=gone)
    assert seen[(True, "owner", "all")] == seen[(False, "owner", "all")] == 6
    assert seen[(True, "reader", "all")] == 6
    assert seen[(False, "reader", "all")] == 2
    assert seen[(False, "guest", "all")] == 2
    assert seen[(False, "guest", "shown")] == 1
    assert seen[(False, "anonymous", "all")] == 0
    assert (
        svc.comment_counts(actor=OWNER, artifact_id=aid, page_id=gone)
        == svc.list_comments(actor=OWNER, artifact_id=aid, page_id=gone)["counts"]
    )
