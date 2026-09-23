"""Alembic 0130 — one comment model; feedback, proposals and guests retired.

Seeds the pre-0130 shape and proves every data move the revision documents:

- a resolved thread becomes ``addressed`` in the newest live version
  published after it (else ``dismissed``, note "resolved");
- an ``artifact_feedback`` row becomes a document comment with the same id,
  author, version, title, body and status, and the table is dropped;
- a proposed version becomes a document comment by its proposer (a note,
  since no object store answers here) and the version row is deleted with
  its blobs queued for deletion;
- ``comments_mode`` maps onto ``comments_open`` (``anyone`` → open,
  ``shared``/``off`` → limited) and ``comments_visible`` defaults on;
- guest invitations and the guest columns are dropped (guest reads deleted,
  guest comments kept authorless);
- stored webhook/watch events drop ``proposal``/``feedback`` (→ ``comment``)
  and a watch drops ``read``.

And that the downgrade restores the old shape.
"""

from __future__ import annotations

import json
from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0129_artifact_watch_default"
_THIS = "0130_artifact_comments_unified"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _x(conn, sql: str, **params) -> None:
    conn.execute(sa.text(sql), params)


def _seed(conn) -> None:
    for uid in ("owner", "reader", "proposer"):
        _x(conn, "INSERT INTO users (id, email, created_at) VALUES (:id, :e, now())", id=uid, e=f"{uid}@example.com")
    for pid, mode in (("p_any", "anyone"), ("p_shared", "shared"), ("p_off", "off")):
        _x(
            conn,
            "INSERT INTO publications (id, share_id, owner_user_id, title, comments_mode, accept_versions_mode, "
            "head_version, next_version) VALUES (:id, :id, 'owner', 'T', :m, 'anyone', 3, 5)",
            id=pid,
            m=mode,
        )
    # p_any: v1 live, v2 live (finalized after the first thread was resolved?
    # no — before), v3 live head, v4 proposed by `proposer` based on v2.
    for n, state, finalized in (
        (1, "live", "now() - interval '3 days'"),
        (2, "live", "now() - interval '2 days'"),
        (3, "live", "now()"),
        (4, "proposed", "now()"),
    ):
        _x(
            conn,
            "INSERT INTO publication_versions (publication_id, number, state, title, note, base_version, "
            "source_type, html_key, source_key, author_user_id, finalized_at) VALUES "
            f"('p_any', :n, :s, :t, :note, :b, 'markdown', :hk, :sk, :a, {finalized})",
            n=n,
            s=state,
            t="Proposal title" if n == 4 else f"v{n}",
            note="tighten intro" if n == 4 else None,
            b=2 if n == 4 else None,
            hk=f"publications/p_any/v{n}/index.html",
            sk=f"publications/p_any/v{n}/source.md",
            a="proposer" if n == 4 else "owner",
        )
    # Threads on p_any: t_fixed on v1 resolved a day ago (v2 was published
    # after v1 and before the resolve → addressed in v2); t_ack on v3 resolved
    # (no later version → dismissed); t_open open; t_guest by a guest.
    sel = json.dumps({"exact": "x", "prefix": "", "suffix": ""})
    for tid, v, resolved, resolved_at, guest in (
        ("t_fixed", 1, True, "now() - interval '1 day'", None),
        ("t_ack", 3, True, "now()", None),
        ("t_open", 1, False, "NULL", None),
        ("t_guest", 1, False, "NULL", "pin_1"),
    ):
        _x(
            conn,
            "INSERT INTO publication_comment_threads (id, publication_id, version_number, selector, body, "
            "author_user_id, author_guest_id, resolved, resolved_by, resolved_at) VALUES "
            f"(:id, 'p_any', :v, CAST(:sel AS jsonb), 'b', :uid, :gid, :r, :by, {resolved_at})",
            id=tid,
            v=v,
            sel=sel,
            uid=None if guest else "reader",
            gid=guest,
            r=resolved,
            by="owner" if resolved else None,
        )
    # Feedback: one open, one addressed in v3.
    _x(
        conn,
        "INSERT INTO artifact_feedback (id, publication_id, version_number, author_user_id, author_label, title, "
        "body_markdown, status) VALUES ('afb_open', 'p_any', 3, 'reader', 'Reader', 'Round 1', '# Notes', 'open')",
    )
    _x(
        conn,
        "INSERT INTO artifact_feedback (id, publication_id, version_number, author_user_id, author_label, title, "
        "body_markdown, status, addressed_in_version, status_note) VALUES "
        "('afb_done', 'p_any', 2, 'reader', 'Reader', NULL, 'fix it', 'addressed', 3, NULL)",
    )
    # Guests: an invitation and a guest read.
    _x(
        conn,
        "INSERT INTO publication_invitations (id, publication_id, name, secret_hash, created_by, expires_at) "
        "VALUES ('pin_1', 'p_any', 'Guest', 'h', 'owner', now() + interval '1 day')",
    )
    _x(
        conn,
        "INSERT INTO artifact_reads (id, publication_id, version_number, user_id, guest_id, anonymous, window_bucket) "
        "VALUES ('ard_g', 'p_any', 3, NULL, 'pin_1', false, now()), "
        "('ard_u', 'p_any', 3, 'reader', NULL, false, now())",
    )
    # Events.
    _x(
        conn,
        "INSERT INTO artifact_webhooks (id, publication_id, url, signing_key, events, created_by) VALUES "
        "('awh_1', 'p_any', 'https://x', 'k', CAST(:e AS jsonb), 'owner')",
        e=json.dumps(["read", "proposal", "feedback", "version"]),
    )
    _x(
        conn,
        "INSERT INTO artifact_watch_channels (id, user_id, name, target_kind, url, signing_key) VALUES "
        "('awc_1', 'reader', 'hook', 'url', 'https://x', 'k')",
    )
    _x(
        conn,
        "INSERT INTO artifact_watches (id, publication_id, user_id, channel_id, events) VALUES "
        "('aw_1', 'p_any', 'reader', 'awc_1', CAST(:e AS jsonb)), "
        "('aw_2', 'p_shared', 'reader', 'awc_1', CAST(:r AS jsonb))",
        e=json.dumps(["feedback", "version"]),
        r=json.dumps(["read"]),
    )


def _rows(conn, sql: str) -> list[dict]:
    return [dict(r) for r in conn.execute(sa.text(sql)).mappings().all()]


def test_0130_moves_every_contribution_into_comments(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed(conn)

    command.upgrade(cfg, _THIS)

    insp = sa.inspect(pg_engine)
    tables = set(insp.get_table_names())
    assert "artifact_feedback" not in tables and "publication_invitations" not in tables
    thread_cols = {c["name"] for c in insp.get_columns("publication_comment_threads")}
    assert {"status", "addressed_in_version", "status_note", "status_by", "status_at", "title"} <= thread_cols
    assert "resolved" not in thread_cols and "author_guest_id" not in thread_cols
    pub_cols = {c["name"] for c in insp.get_columns("publications")}
    assert {"comments_open", "comments_visible"} <= pub_cols
    assert "comments_mode" not in pub_cols and "accept_versions_mode" not in pub_cols
    assert "guest_id" not in {c["name"] for c in insp.get_columns("artifact_reads")}
    assert "author_guest_id" not in {c["name"] for c in insp.get_columns("publication_versions")}

    with pg_engine.connect() as conn:
        threads = {r["id"]: r for r in _rows(conn, "SELECT * FROM publication_comment_threads")}
        pubs = {r["id"]: r for r in _rows(conn, "SELECT id, comments_open, comments_visible FROM publications")}
        versions = _rows(conn, "SELECT number, state FROM publication_versions WHERE publication_id = 'p_any'")
        outbox = {r["object_key"] for r in _rows(conn, "SELECT object_key FROM publication_blob_deletions")}
        reads = _rows(conn, "SELECT id FROM artifact_reads")
        hook = _rows(conn, "SELECT events FROM artifact_webhooks")[0]["events"]
        watches = {r["id"]: r["events"] for r in _rows(conn, "SELECT id, events FROM artifact_watches")}

    # Resolved threads.
    assert threads["t_fixed"]["status"] == "addressed" and threads["t_fixed"]["addressed_in_version"] == 2
    assert threads["t_fixed"]["status_by"] == "owner"
    assert threads["t_ack"]["status"] == "dismissed" and threads["t_ack"]["status_note"] == "resolved"
    assert threads["t_open"]["status"] == "open"
    # A guest's comment stays, authorless.
    assert threads["t_guest"]["author_user_id"] is None and threads["t_guest"]["status"] == "open"

    # Feedback → document comments, same ids.
    assert threads["afb_open"]["selector"] is None and threads["afb_open"]["title"] == "Round 1"
    assert threads["afb_open"]["body"] == "# Notes" and threads["afb_open"]["status"] == "open"
    assert threads["afb_open"]["author_user_id"] == "reader" and threads["afb_open"]["version_number"] == 3
    assert threads["afb_done"]["status"] == "addressed" and threads["afb_done"]["addressed_in_version"] == 3

    # The proposed version → a document comment by its proposer, on its base.
    proposals = [t for t in threads.values() if (t["title"] or "").startswith("Proposed version v4")]
    assert len(proposals) == 1
    note = proposals[0]
    assert note["selector"] is None and note["author_user_id"] == "proposer" and note["version_number"] == 2
    assert "tighten intro" in note["body"] and note["status"] == "open"
    assert sorted(v["number"] for v in versions) == [1, 2, 3]
    assert all(v["state"] == "live" for v in versions)
    assert {"publications/p_any/v4/index.html", "publications/p_any/v4/source.md"} <= outbox

    # Settings.
    assert pubs["p_any"]["comments_open"] is True
    assert pubs["p_shared"]["comments_open"] is False and pubs["p_off"]["comments_open"] is False
    assert all(p["comments_visible"] is True for p in pubs.values())

    # Guest read gone, the user's read kept.
    assert [r["id"] for r in reads] == ["ard_u"]

    # Events.
    assert hook == ["read", "comment", "version"]
    assert watches["aw_1"] == ["comment", "version"] and watches["aw_2"] == ["version"]


def test_0130_downgrade_restores_the_old_shape(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed(conn)
    command.upgrade(cfg, _THIS)
    command.downgrade(cfg, _PREV)

    insp = sa.inspect(pg_engine)
    tables = set(insp.get_table_names())
    assert {"artifact_feedback", "publication_invitations"} <= tables
    thread_cols = {c["name"] for c in insp.get_columns("publication_comment_threads")}
    assert {"resolved", "resolved_by", "resolved_at", "author_guest_id"} <= thread_cols
    assert "status" not in thread_cols
    pub_cols = {c["name"] for c in insp.get_columns("publications")}
    assert {"comments_mode", "accept_versions_mode"} <= pub_cols and "comments_open" not in pub_cols
    with pg_engine.connect() as conn:
        feedback = {r["id"]: r for r in _rows(conn, "SELECT * FROM artifact_feedback")}
        modes = {r["id"]: r["comments_mode"] for r in _rows(conn, "SELECT id, comments_mode FROM publications")}
        resolved = {r["id"]: r["resolved"] for r in _rows(conn, "SELECT id, resolved FROM publication_comment_threads")}
    assert feedback["afb_open"]["body_markdown"] == "# Notes" and feedback["afb_done"]["status"] == "addressed"
    assert modes == {"p_any": "anyone", "p_shared": "shared", "p_off": "shared"}
    assert resolved["t_fixed"] is True and resolved["t_open"] is False

    # And up again cleanly.
    command.upgrade(cfg, _THIS)
