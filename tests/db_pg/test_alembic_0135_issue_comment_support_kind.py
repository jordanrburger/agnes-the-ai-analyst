"""Alembic 0135 — relabelling the tracker's comments `support`.

**The discriminator is exact once and never again**, which is the whole
reason this test exists rather than a reading of the SQL. A row that is
`author_kind='admin'` with an `external_comment_id` and no `author_id` can
only be a tracker agent's comment synced in, because until this release
nothing written locally was ever sent to the tracker. The release this
migration ships with is what starts sending them, so a moment after it runs
the same three conditions match a locally written admin comment too and the
expression starts lying.

Migrations run before the app serves, so the window is closed by ordering.
What is not closed by ordering is somebody later reading those three
conditions as a rule. 0061's docstring records a discriminator that was wrong
until a test like this one caught it.

The rows below are the four shapes the column can hold at that instant, and
only one of them may move.
"""

from __future__ import annotations

import re
from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0134_issue_comment_attachments"
_THIS = "0135_issue_comment_support_kind"

_INDEX = "idx_issue_comments_send_pending"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _seed(conn) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO issue_reports (id, number, title, kind, status, created_by) "
            "VALUES ('iss_1', 9001, 'a report', 'bug', 'open', 'u1')"
        )
    )
    # (id, author_id, author_kind, external_comment_id)
    rows = (
        # Synced from the tracker: no local identity, carries the id it came
        # with. The one shape that moves.
        ("isc_synced", None, "admin", "10234"),
        # Written here by an admin and never sent. Its kind must survive: the
        # release this migration ships with is what starts sending these, and
        # relabelling one would take it out of the outbound queue for good.
        ("isc_local_admin", "u2", "admin", None),
        # Written here by an admin and already sent, which cannot exist yet
        # and is exactly what the discriminator stops being able to tell apart
        # a moment from now. `author_id` is what keeps it still.
        ("isc_local_admin_sent", "u2", "admin", "10999"),
        # The reporter's own, both ways round. Never touched.
        ("isc_reporter", "u1", "reporter", None),
        ("isc_reporter_sent", "u1", "reporter", "10555"),
    )
    for cid, author_id, kind, external in rows:
        conn.execute(
            sa.text(
                "INSERT INTO issue_comments "
                "  (id, issue_id, issue_owner_id, author_id, author_kind, body, external_comment_id) "
                "VALUES (:id, 'iss_1', 'u1', :author_id, :kind, 'text', :external)"
            ),
            {"id": cid, "author_id": author_id, "kind": kind, "external": external},
        )


def _kinds(conn) -> dict:
    return {r[0]: r[1] for r in conn.execute(sa.text("SELECT id, author_kind FROM issue_comments")).fetchall()}


def _index_kinds(conn) -> set[str]:
    """The author kinds named in the queue index's own predicate.

    Read back from `pg_indexes` rather than compared as text: Postgres prints
    its own normalisation, and it is not even the same shape either side of
    this migration — ``((author_kind)::text = 'reporter'::text)`` before, an
    ``= ANY (ARRAY[...])`` after. The literals are the stable thing.
    """
    indexdef = conn.execute(
        sa.text("SELECT indexdef FROM pg_indexes WHERE indexname = :n"), {"n": _INDEX}
    ).scalar_one()
    predicate = indexdef[indexdef.index(" WHERE ") :]
    return set(re.findall(r"'([a-z_]+)'", predicate))


def test_only_the_tracker_s_own_comments_are_relabelled(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed(conn)

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        kinds = _kinds(conn)

    assert kinds["isc_synced"] == "support"
    # `author_id IS NULL` is what makes the discriminator exact rather than
    # merely likely. Drop it and both of these move, and an admin's own reply
    # is badged as though support wrote it.
    assert kinds["isc_local_admin"] == "admin"
    assert kinds["isc_local_admin_sent"] == "admin"
    assert kinds["isc_reporter"] == "reporter"
    assert kinds["isc_reporter_sent"] == "reporter"


def test_the_queue_index_widens_to_the_kinds_the_queue_selects(pg_engine):
    """A partial index serves a query only when the planner can prove the
    query's predicate implies the index's. The queue reads
    `OUTBOUND_AUTHOR_KINDS_SQL`; leave the index on `= 'reporter'` and it
    degrades to a scan with nothing failing."""
    from alembic import command

    from src.models.issue_reports import OUTBOUND_AUTHOR_KINDS

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        assert _index_kinds(conn) == {"reporter"}

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        assert _index_kinds(conn) == set(OUTBOUND_AUTHOR_KINDS)
        assert "support" not in _index_kinds(conn)


def test_it_is_idempotent_and_reversible(pg_engine):
    """Down puts both the kinds and the predicate back, because downgrading
    means running code that knows two kinds: a `support` row left behind would
    sit in a vocabulary that version cannot render."""
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _seed(conn)

    command.upgrade(cfg, _THIS)
    command.downgrade(cfg, _PREV)

    with pg_engine.connect() as conn:
        assert _kinds(conn)["isc_synced"] == "admin"
        assert _index_kinds(conn) == {"reporter"}

    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        assert _kinds(conn)["isc_synced"] == "support"
        assert _kinds(conn)["isc_local_admin"] == "admin"
