"""artifacts — one comment model; feedback and proposed versions retired.

Product decision (2026-09-23): there is ONE way to contribute to an artifact
someone else owns — a comment. Two kinds share one table,
``publication_comment_threads``:

- a **passage comment** anchors to a quote (``selector`` set), exactly as
  before;
- a **document comment** has no anchor (``selector`` NULL) and a Markdown body
  of up to 200 KB — what a reviewer's assistant sends. It replaces both the
  ``artifact_feedback`` table and proposed versions.

Every thread now has a lifecycle — ``status`` ``open`` / ``addressed`` (with
``addressed_in_version``) / ``dismissed`` (with an optional
``status_note``) — set by an Editor; ``status_by``/``status_at`` record who
set it and when (they replace ``resolved_by``/``resolved_at``).

Data moves, in order:

1. **Resolved threads.** ``resolved = true`` becomes ``addressed`` in the
   newest live version published after the thread's own version and no later
   than the resolve (the version that most plausibly fixed it); with no such
   version it becomes ``dismissed`` with the note ``resolved``. ``resolved``
   is then dropped.
2. **Feedback.** Every ``artifact_feedback`` row becomes a document comment
   with the same id, author, version, title, body and status; the table is
   dropped.
3. **Proposed versions.** Each becomes a document comment by its proposer on
   the version it was based on (the head when it named none). The body is the
   proposed Markdown when the object store can be read at migration time
   (``source.md``, else the HTML in a fenced block), otherwise a note naming
   the version, its title and note. The version row is then DELETED and its
   blobs queued on the ``publication_blob_deletions`` outbox, like any other
   version delete — only Editors publish versions from now on.
4. **Settings.** ``comments_mode`` becomes two toggles:
   ``comments_open`` ("anyone who can open it may comment" — ``anyone`` ->
   true, ``shared``/``off`` -> false) and ``comments_visible`` (everyone sees
   every thread — true for all existing artifacts). ``accept_versions_mode``
   is dropped.
5. **Guest invitations** are removed: external sharing is a public link with
   an optional password. ``publication_invitations`` is dropped, and so are
   the ``author_guest_id`` / ``guest_id`` columns. Guest reads are deleted;
   guest-authored comments and replies stay, authorless.
6. **Events.** Stored webhook and watch event lists drop ``proposal`` and
   ``feedback`` (both become ``comment``); a watch also drops ``read``
   (owner webhooks only now) and falls back to ``version`` when nothing is
   left.

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0130_artifact_comments_unified
Revises: 0129_artifact_watch_default
Create Date: 2026-09-23
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision: str = "0130_artifact_comments_unified"
down_revision: str | None = "0129_artifact_watch_default"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

log = logging.getLogger(__name__)

_THREADS = "publication_comment_threads"
_FEEDBACK = "artifact_feedback"
_STATUS_INDEX = "ix_pub_comment_threads_pub_status"
_READS_INDEX = "ux_artifact_reads_window"
_MAX_BODY_BYTES = 200 * 1024


def _tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def _columns(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _clip(text: str) -> str:
    data = text.encode("utf-8")
    if len(data) <= _MAX_BODY_BYTES:
        return text
    return data[: _MAX_BODY_BYTES - 64].decode("utf-8", "ignore") + "\n\n… (truncated)"


def _proposal_text(version: dict) -> str | None:
    """The proposed document as Markdown, when the object store answers.

    Best-effort by design: a migration must not fail because a bucket is
    unreachable, and on a test database there is no bucket at all.
    """
    try:
        from src.artifacts.store import publications_object_store

        store = publications_object_store()
        if version.get("source_key"):
            data = store.get_bytes(version["source_key"])
            if data is not None:
                return data.decode("utf-8", "replace")
        if version.get("html_key"):
            data = store.get_bytes(version["html_key"])
            if data is not None:
                return "```html\n" + data.decode("utf-8", "replace") + "\n```"
    except Exception:  # noqa: BLE001 — see the docstring
        log.warning("0130: could not read proposed v%s's content; a note replaces it", version.get("number"))
    return None


def _migrate_threads(bind) -> None:
    cols = _columns(bind, _THREADS)
    if "status" not in cols:
        op.add_column(_THREADS, sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'open'")))
        op.add_column(_THREADS, sa.Column("addressed_in_version", sa.Integer(), nullable=True))
        op.add_column(_THREADS, sa.Column("status_note", sa.Text(), nullable=True))
        op.add_column(_THREADS, sa.Column("title", sa.Text(), nullable=True))
    op.alter_column(_THREADS, "selector", nullable=True)
    if "resolved" in cols:
        op.execute(
            sa.text(
                f"""
                UPDATE {_THREADS} t
                   SET status = 'addressed',
                       addressed_in_version = (
                         SELECT MAX(v.number) FROM publication_versions v
                          WHERE v.publication_id = t.publication_id AND v.state = 'live'
                            AND v.number > t.version_number
                            AND (t.resolved_at IS NULL OR v.finalized_at IS NULL OR v.finalized_at <= t.resolved_at))
                 WHERE t.resolved
                """
            )
        )
        op.execute(
            sa.text(
                f"UPDATE {_THREADS} SET status = 'dismissed', status_note = 'resolved' "
                "WHERE resolved AND addressed_in_version IS NULL"
            )
        )
        op.alter_column(_THREADS, "resolved_by", new_column_name="status_by")
        op.alter_column(_THREADS, "resolved_at", new_column_name="status_at")
        op.drop_column(_THREADS, "resolved")
    op.create_check_constraint(
        "ck_pub_comment_threads_status", _THREADS, "status IN ('open', 'addressed', 'dismissed')"
    )
    op.create_check_constraint(
        "ck_pub_comment_threads_addressed", _THREADS, "(status = 'addressed') = (addressed_in_version IS NOT NULL)"
    )
    op.create_index(_STATUS_INDEX, _THREADS, ["publication_id", "status", "created_at"], if_not_exists=True)


def _migrate_feedback(bind) -> None:
    if _FEEDBACK not in _tables(bind):
        return
    op.execute(
        sa.text(
            f"""
            INSERT INTO {_THREADS}
              (id, publication_id, version_number, selector, body, title, author_user_id, author_guest_id,
               status, addressed_in_version, status_note, status_at, created_at)
            SELECT id, publication_id, version_number, NULL, body_markdown, title, author_user_id, author_guest_id,
                   status, addressed_in_version, status_note,
                   CASE WHEN status = 'open' THEN NULL ELSE updated_at END, created_at
              FROM {_FEEDBACK}
            ON CONFLICT (id) DO NOTHING
            """
        )
    )
    op.drop_table(_FEEDBACK)


def _migrate_proposals(bind) -> None:
    rows = (
        bind.execute(
            sa.text(
                """
                SELECT v.publication_id, v.number, v.title, v.note, v.base_version, v.author_user_id,
                       v.author_guest_id, v.html_key, v.source_key, v.queries_key, v.reserved_at,
                       p.head_version, p.owner_user_id
                  FROM publication_versions v JOIN publications p ON p.id = v.publication_id
                 WHERE v.state = 'proposed'
                 ORDER BY v.publication_id, v.number
                """
            )
        )
        .mappings()
        .all()
    )
    for row in rows:
        version = dict(row)
        on = version.get("base_version") or version.get("head_version") or version["number"]
        text = _proposal_text(version)
        header = f"Proposed version v{version['number']}"
        if version.get("title"):
            header += f" — {version['title']}"
        if text is None:
            parts = [
                f"**{header}.**",
                "",
                (
                    "Proposed versions were retired; this comment replaces it. Its content could not be "
                    "carried over automatically — ask the author for the text if it is still needed."
                ),
            ]
            if version.get("note"):
                parts += ["", f"Note: {version['note']}"]
            body = "\n".join(parts)
        else:
            body = _clip(text)
        bind.execute(
            sa.text(
                f"""
                INSERT INTO {_THREADS}
                  (id, publication_id, version_number, selector, body, title, author_user_id, author_guest_id,
                   status, created_at)
                VALUES (:id, :pid, :n, NULL, :body, :title, :uid, :gid, 'open', :created)
                """
            ),
            {
                "id": f"pct_{uuid4().hex[:16]}",
                "pid": version["publication_id"],
                "n": int(on),
                "body": body,
                "title": header[:200],
                # A proposal with no recorded author (an agent-only write) is
                # attributed to the artifact's owner rather than lost.
                "uid": version.get("author_user_id")
                or (None if version.get("author_guest_id") else version["owner_user_id"]),
                "gid": version.get("author_guest_id"),
                "created": version["reserved_at"],
            },
        )
        keys = [k for k in (version.get("html_key"), version.get("source_key"), version.get("queries_key")) if k]
        for key in keys:
            bind.execute(
                sa.text(
                    "INSERT INTO publication_blob_deletions (id, object_key, publication_id) VALUES (:id, :k, :pid)"
                ),
                {"id": f"pbd_{uuid4().hex[:16]}", "k": key, "pid": version["publication_id"]},
            )
        bind.execute(
            sa.text("DELETE FROM publication_versions WHERE publication_id = :pid AND number = :n"),
            {"pid": version["publication_id"], "n": version["number"]},
        )


def _migrate_settings(bind) -> None:
    cols = _columns(bind, "publications")
    if "comments_open" not in cols:
        op.add_column(
            "publications", sa.Column("comments_open", sa.Boolean(), nullable=False, server_default=sa.text("true"))
        )
        op.add_column(
            "publications",
            sa.Column("comments_visible", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        )
    if "comments_mode" in cols:
        op.execute(sa.text("UPDATE publications SET comments_open = (comments_mode = 'anyone')"))
        op.drop_column("publications", "comments_mode")
    if "accept_versions_mode" in cols:
        op.drop_column("publications", "accept_versions_mode")


def _drop_guests(bind) -> None:
    """Guest invitations are gone: external sharing is a public link (with an
    optional password). Guest reads are deleted (they were never people,
    just counts, and the dedup index cannot hold them once ``guest_id`` is
    gone); guest-authored comments and replies stay, authorless — the UI
    labels them "former guest"."""
    tables = _tables(bind)
    if "artifact_reads" in tables and "guest_id" in _columns(bind, "artifact_reads"):
        op.execute(sa.text("DELETE FROM artifact_reads WHERE guest_id IS NOT NULL"))
        op.execute(sa.text(f"DROP INDEX IF EXISTS {_READS_INDEX}"))
        op.drop_column("artifact_reads", "guest_id")
        op.execute(
            sa.text(
                f"CREATE UNIQUE INDEX IF NOT EXISTS {_READS_INDEX} ON artifact_reads "
                "(publication_id, COALESCE(user_id, ''), anonymous, window_bucket)"
            )
        )
    for table in (_THREADS, "publication_comment_replies", "publication_versions"):
        if table in tables and "author_guest_id" in _columns(bind, table):
            op.drop_column(table, "author_guest_id")
    if "publication_invitations" in tables:
        op.drop_index("ix_pub_invitations_pub", table_name="publication_invitations", if_exists=True)
        op.drop_table("publication_invitations")


def _restore_guests(bind) -> None:
    tables = _tables(bind)
    for table in (_THREADS, "publication_comment_replies", "publication_versions"):
        if table in tables and "author_guest_id" not in _columns(bind, table):
            op.add_column(table, sa.Column("author_guest_id", sa.String(), nullable=True))
    if "artifact_reads" in tables and "guest_id" not in _columns(bind, "artifact_reads"):
        op.add_column("artifact_reads", sa.Column("guest_id", sa.String(), nullable=True))
        op.execute(sa.text(f"DROP INDEX IF EXISTS {_READS_INDEX}"))
        op.execute(
            sa.text(
                f"CREATE UNIQUE INDEX IF NOT EXISTS {_READS_INDEX} ON artifact_reads "
                "(publication_id, COALESCE(user_id, ''), COALESCE(guest_id, ''), anonymous, window_bucket)"
            )
        )
    if "publication_invitations" not in tables:
        op.create_table(
            "publication_invitations",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column(
                "publication_id", sa.String(), sa.ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("name", sa.Text(), nullable=False),
            sa.Column("secret_hash", sa.Text(), nullable=False),
            sa.Column("created_by", sa.String(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
            ),
            sa.Column("may_propose", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        )
        op.create_index("ix_pub_invitations_pub", "publication_invitations", ["publication_id"])


def _clean_events(events, *, watch: bool) -> list[str]:
    out: list[str] = []
    for kind in events or []:
        kind = "comment" if kind in ("proposal", "feedback") else kind
        if watch and kind == "read":
            continue
        if kind in ("read", "version", "comment") and kind not in out:
            out.append(kind)
    if not out:
        out = ["version"]
    return out


def _migrate_events(bind) -> None:
    tables = _tables(bind)
    for table, watch in (("artifact_webhooks", False), ("artifact_watches", True)):
        if table not in tables:
            continue
        for row in bind.execute(sa.text(f"SELECT id, events FROM {table}")).mappings().all():
            events = row["events"]
            if isinstance(events, str):
                events = json.loads(events)
            cleaned = _clean_events(events, watch=watch)
            if cleaned != list(events or []):
                bind.execute(
                    sa.text(f"UPDATE {table} SET events = CAST(:e AS jsonb) WHERE id = :id"),
                    {"e": json.dumps(cleaned), "id": row["id"]},
                )


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if _THREADS not in tables or "publications" not in tables:
        return
    _migrate_threads(bind)
    _migrate_feedback(bind)
    _migrate_proposals(bind)
    _migrate_settings(bind)
    _drop_guests(bind)
    _migrate_events(bind)


def downgrade() -> None:
    """Restore the pre-0130 shape. Document comments go back to
    ``artifact_feedback``; proposed versions stay gone (their blobs were
    queued for deletion) — they remain document comments' content there."""
    bind = op.get_bind()
    tables = _tables(bind)
    if _THREADS not in tables or "publications" not in tables:
        return
    pub_cols = _columns(bind, "publications")
    if "accept_versions_mode" not in pub_cols:
        op.add_column(
            "publications",
            sa.Column("accept_versions_mode", sa.String(), nullable=False, server_default=sa.text("'off'")),
        )
    if "comments_mode" not in pub_cols:
        op.add_column(
            "publications", sa.Column("comments_mode", sa.String(), nullable=False, server_default=sa.text("'anyone'"))
        )
    if "comments_open" in pub_cols:
        op.execute(
            sa.text("UPDATE publications SET comments_mode = CASE WHEN comments_open THEN 'anyone' ELSE 'shared' END")
        )
        op.drop_column("publications", "comments_open")
        op.drop_column("publications", "comments_visible")
    _restore_guests(bind)

    if _FEEDBACK not in tables:
        op.create_table(
            _FEEDBACK,
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column(
                "publication_id", sa.String(), sa.ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("version_number", sa.Integer(), nullable=False),
            sa.Column("author_user_id", sa.String(), nullable=True),
            sa.Column("author_guest_id", sa.String(), nullable=True),
            sa.Column("author_label", sa.Text(), nullable=False),
            sa.Column("title", sa.Text(), nullable=True),
            sa.Column("body_markdown", sa.Text(), nullable=False),
            sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'open'")),
            sa.Column("addressed_in_version", sa.Integer(), nullable=True),
            sa.Column("status_note", sa.Text(), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
            ),
            sa.CheckConstraint("status IN ('open', 'addressed', 'dismissed')", name="ck_artifact_feedback_status"),
            sa.CheckConstraint(
                "author_user_id IS NOT NULL OR author_guest_id IS NOT NULL", name="ck_artifact_feedback_author"
            ),
            sa.CheckConstraint(
                "(status = 'addressed') = (addressed_in_version IS NOT NULL)", name="ck_artifact_feedback_addressed"
            ),
        )
        op.create_index(
            "ix_artifact_feedback_pub_status_created", _FEEDBACK, ["publication_id", "status", "created_at"]
        )

    thread_cols = _columns(bind, _THREADS)
    if "status" in thread_cols:
        op.execute(
            sa.text(
                f"""
                INSERT INTO {_FEEDBACK}
                  (id, publication_id, version_number, author_user_id, author_guest_id, author_label, title,
                   body_markdown, status, addressed_in_version, status_note, created_at, updated_at)
                SELECT id, publication_id, version_number, author_user_id, author_guest_id, 'a reader', title,
                       body, status, addressed_in_version, status_note, created_at, COALESCE(status_at, created_at)
                  FROM {_THREADS}
                 WHERE selector IS NULL AND (author_user_id IS NOT NULL OR author_guest_id IS NOT NULL)
                """
            )
        )
        op.execute(sa.text(f"DELETE FROM {_THREADS} WHERE selector IS NULL"))
        op.add_column(_THREADS, sa.Column("resolved", sa.Boolean(), nullable=False, server_default=sa.text("false")))
        op.execute(sa.text(f"UPDATE {_THREADS} SET resolved = (status <> 'open')"))
        op.drop_index(_STATUS_INDEX, table_name=_THREADS, if_exists=True)
        op.drop_constraint("ck_pub_comment_threads_addressed", _THREADS, type_="check")
        op.drop_constraint("ck_pub_comment_threads_status", _THREADS, type_="check")
        op.drop_column(_THREADS, "title")
        op.drop_column(_THREADS, "status_note")
        op.drop_column(_THREADS, "addressed_in_version")
        op.drop_column(_THREADS, "status")
        op.alter_column(_THREADS, "status_by", new_column_name="resolved_by")
        op.alter_column(_THREADS, "status_at", new_column_name="resolved_at")
    op.alter_column(_THREADS, "selector", nullable=False)
