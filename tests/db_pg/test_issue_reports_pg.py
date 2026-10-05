"""Issue reports + comments — repository contract, on Postgres.

PG-side by necessity, not by preference: ``issue_reports``/``issue_comments``
are Postgres-only tables (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend
discipline"), so Postgres is the only backend on which any of this can run at
all. Pattern follows ``tests/db_pg/test_semantic_feedback_pg.py``: a local
``repo`` fixture runs the Alembic ladder to head against ``pg_engine`` and
hands back the repository instance directly.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.issue_reports_pg import IssueReportsPgRepository

    return IssueReportsPgRepository(pg_engine)


def test_create_returns_open_row_with_number(repo):
    row = repo.create(
        title="Tables render raw",
        body="while streaming",
        kind="bug",
        created_by="u1",
        created_by_email="a@example.com",
        source_surface="web",
        page_url="/chat?session=abc",
        context={"app_version": "0.98.3"},
    )
    assert row["id"].startswith("iss_") and row["status"] == "open"
    assert isinstance(row["number"], int) and row["comment_count"] == 0
    assert row["context_json"] == {"app_version": "0.98.3"}


def test_numbers_are_monotonic_and_get_accepts_every_form(repo):
    a = repo.create(
        title="a",
        body=None,
        kind="bug",
        created_by="u1",
        created_by_email=None,
        source_surface="cli",
        page_url=None,
        context=None,
    )
    b = repo.create(
        title="b",
        body=None,
        kind="request",
        created_by="u1",
        created_by_email=None,
        source_surface="mcp",
        page_url=None,
        context=None,
    )
    assert b["number"] == a["number"] + 1
    assert repo.get(a["id"])["id"] == a["id"]
    assert repo.get(str(a["number"]))["id"] == a["id"]
    assert repo.get(f"#{a['number']}")["id"] == a["id"]
    assert repo.get("999999") is None and repo.get("iss_nope") is None


def test_list_for_user_is_scoped_in_sql(repo):
    mine = repo.create(
        title="mine",
        body=None,
        kind="bug",
        created_by="u1",
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )
    repo.create(
        title="theirs",
        body=None,
        kind="bug",
        created_by="u2",
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )
    assert [r["id"] for r in repo.list_for_user("u1")] == [mine["id"]]
    assert repo.count_for_user("u1") == 1 and repo.count_all() == 2
    assert len(repo.list_all(limit=1)) == 1


def test_comment_bumps_activity_and_count(repo):
    row = repo.create(
        title="x",
        body=None,
        kind="question",
        created_by="u1",
        created_by_email="a@example.com",
        source_surface="web",
        page_url=None,
        context=None,
    )
    c = repo.add_comment(
        row["id"], author_id="admin1", author_email="ops@example.com", author_kind="admin", body="Looking into it"
    )
    assert c["id"].startswith("isc_") and c["issue_owner_id"] == "u1"
    again = repo.get(row["id"])
    assert again["comment_count"] == 1 and again["last_activity_at"] >= row["last_activity_at"]
    assert [x["body"] for x in repo.list_comments(row["id"])] == ["Looking into it"]


def test_resolve_is_a_guarded_transition(repo):
    from src.repositories.issue_reports_pg import IssueAlreadyResolved

    row = repo.create(
        title="x",
        body=None,
        kind="bug",
        created_by="u1",
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )
    done = repo.resolve(row["id"], resolved_by="admin1", resolution_note="fixed in 0.99.0")
    assert done["status"] == "resolved" and done["resolved_by"] == "admin1"
    with pytest.raises(IssueAlreadyResolved):
        repo.resolve(row["id"], resolved_by="admin2", resolution_note=None)
    assert repo.resolve("iss_missing", resolved_by="admin1", resolution_note=None) is None


def test_screenshot_and_webhook_marks(repo):
    row = repo.create(
        title="x",
        body=None,
        kind="bug",
        created_by="u1",
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )
    repo.set_screenshot(row["id"], f"issues/{row['id']}/screenshot.png")
    repo.mark_webhook_delivered(row["id"])
    again = repo.get(row["id"])
    assert again["screenshot_path"].endswith("screenshot.png") and again["webhook_delivered_at"] is not None


# ── resolving a report by the identifier the reader is actually holding ─────
#
# `get` is the ONLY resolver (every surface — REST, CLI, MCP, the web deep
# link — reaches it), so what it accepts is what "which ids work" means
# everywhere. These pin the third form, the support tracker's key, and the
# edges that come with it: it has no unique constraint, it is NULL for most
# rows, and it is the one form a person retypes.


def _filed(repo, *, title: str, key: str | None = None, owner: str = "u1") -> dict:
    row = repo.create(
        title=title,
        body=None,
        kind="bug",
        created_by=owner,
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )
    if key:
        assert repo.mark_external_filed(row["id"], external_key=key)
    return row


def test_get_resolves_the_tracker_key(repo):
    """Once the list and the drawer show the tracker's key as the report's
    identifier, that is the first thing a reader copies into a link or a
    command. It has to resolve, or the identifier on screen and the identifier
    the system takes are two different things."""
    row = _filed(repo, title="mirrored", key="TEAG-123")
    assert repo.get("TEAG-123")["id"] == row["id"]


def test_the_tracker_key_is_matched_without_regard_to_case(repo):
    """The number and the id are generated and nobody retypes them, so both
    stay exact. The tracker key is the one form that comes out of an email by
    hand, and `teag-123` is what a reader types."""
    row = _filed(repo, title="mirrored", key="TEAG-123")
    for spelling in ("teag-123", "Teag-123", "TEAG-123", "  TEAG-123  "):
        assert repo.get(spelling)["id"] == row["id"], spelling


def test_a_blank_key_cannot_be_matched_by_a_blank_ref(repo):
    """The one way a blank ref could match something unintended.

    NULL is the NORMAL state of `external_key` — its absence IS the outbound
    send queue — and SQL never matches NULL, so an unfiled report is safe by
    construction. `''` is different: no writer can produce it
    (`mark_external_filed` raises, `app/api/support.py::_text` maps blank to
    NULL) but the column has no CHECK, so the row is representable — which is
    why this test writes one directly rather than through the repository. A
    blank ref must resolve to nothing, not to it.
    """
    import sqlalchemy as sa

    _filed(repo, title="never filed")
    blank = _filed(repo, title="blank key")
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_reports SET external_key = '' WHERE id = :id"), {"id": blank["id"]}
        )

    assert repo.get("") is None
    assert repo.get("   ") is None
    # And the row is still reachable the ordinary ways, so this is a refusal
    # of the blank REF, not a row quarantined out of the resolver.
    assert repo.get(blank["id"])["id"] == blank["id"]


def test_the_row_id_wins_over_a_tracker_key_that_collides_with_it(repo):
    """An external tracker chooses `external_key` and can be pushed any
    string. If it names another report's `iss_` id, addressing that report by
    its own id must still reach it — the tracker must not be able to shadow a
    row by id."""
    victim = _filed(repo, title="victim")
    shadow = _filed(repo, title="shadow", key=victim["id"])
    got = repo.get(victim["id"])
    assert got["id"] == victim["id"], "the id is the id"
    assert got["id"] != shadow["id"]


def test_an_ambiguous_tracker_key_resolves_to_nothing(repo):
    """Nothing enforces uniqueness on `external_key` — the namespace is the
    tracker's, not ours — so two rows CAN carry the same key.

    The first answer here was "the newest one, deterministically", and it was
    wrong. Every write surface resolves a ref and then mutates the row it got
    back (`add_comment`, `resolve`, `unlink_external`), so a
    deterministic-but-arbitrary winner does not merely show the wrong report,
    it redirects a comment or a resolution onto it. Refusing is the safe
    failure: the caller is told the ref is not available, and the `iss_` id —
    never ambiguous — still reaches either report. (Devin Review.)

    Note what is NOT refused: the duplicate is still stored. Nothing fails at
    write time, so a tracker that pushes a colliding key keeps syncing.
    """
    first = _filed(repo, title="first", key="DUP-1")
    assert repo.get("DUP-1")["id"] == first["id"], "one match is not ambiguous"

    second = _filed(repo, title="second", key="DUP-1")
    assert repo.get("DUP-1") is None, "two are, so it resolves to neither"
    assert repo.get("dup-1") is None, "case-folding does not smuggle one back"
    for row in (first, second):
        assert repo.get(row["id"])["id"] == row["id"], "and both stay reachable by id"


def test_an_ambiguous_key_never_outranks_an_exact_id(repo):
    """The id is unique, so a match on it is the answer however many tracker
    keys also collided with the same string — the ambiguity refusal must not
    swallow a row addressed by its own id."""
    victim = _filed(repo, title="victim")
    _filed(repo, title="shadow one", key=victim["id"])
    _filed(repo, title="shadow two", key=victim["id"])
    assert repo.get(victim["id"])["id"] == victim["id"]


def test_a_numeric_ref_is_still_the_local_number(repo):
    """`42` has meant the local number since before tracker keys existed, and
    `agnes issue show 42` is built on that. A tracker whose keys happen to be
    numeric must not silently change what an existing link resolves to."""
    local = _filed(repo, title="local")
    decoy = _filed(repo, title="decoy", key=str(local["number"]))
    assert repo.get(str(local["number"]))["id"] == local["id"]
    assert repo.get(f"#{local['number']}")["id"] == local["id"]
    assert decoy["id"] != local["id"]


def test_an_unknown_tracker_key_is_simply_absent(repo):
    _filed(repo, title="mirrored", key="TEAG-123")
    assert repo.get("TEAG-999") is None
    assert repo.get("iss_nope") is None


def test_no_ref_form_costs_a_scan_of_every_report(repo):
    """The plan, not just the answer.

    `get` resolves its three forms in ONE statement, and a disjunction is only
    as indexed as its worst arm: with no index matching `UPPER(external_key)`,
    the whole `OR` degraded to a sequential scan and took the ORDINARY `iss_…`
    read down with it — every drawer open, every comment, every screenshot
    fetch, every outbound delivery. Measured here at 20 000 rows before
    migration 0131: 9.2 ms and a Seq Scan for an exact id the primary key
    answers in 0.09 ms. (Devin Review.)

    Asserting on the plan rather than a wall-clock threshold: the regression
    is "stopped using an index", which is exactly what EXPLAIN reports and
    what a timing assertion would flake on.
    """
    import sqlalchemy as sa

    with repo._engine.begin() as conn:
        conn.execute(
            sa.text(
                """
                INSERT INTO issue_reports
                       (id, title, kind, status, created_by, source_surface,
                        created_at, updated_at, last_activity_at, external_key)
                SELECT 'iss_bulk_' || g, 't' || g, 'bug', 'open', 'u1', 'web',
                       now(), now(), now(),
                       CASE WHEN MOD(g, 3) = 0 THEN 'BULK-' || g ELSE NULL END
                  FROM generate_series(1, 20000) g
                """
            )
        )
        # Without fresh statistics the planner may pick an index on row-count
        # guesses alone, which would pass this test on a table it knows
        # nothing about and prove nothing.
        conn.execute(sa.text("ANALYZE issue_reports"))

    statement = (
        "SELECT r.*, (SELECT COUNT(*) FROM issue_comments c WHERE c.issue_id = r.id) AS comment_count "
        "FROM issue_reports r "
        "WHERE (r.id = :ref OR (r.external_key IS NOT NULL AND UPPER(BTRIM(r.external_key)) = UPPER(:ref))) "
        "ORDER BY (r.id = :ref) DESC, r.number DESC LIMIT 1"
    )
    with repo._engine.connect() as conn:
        for ref in ("iss_bulk_10000", "BULK-9999", "bulk-9999", "iss_nope", "NOPE-1"):
            plan = "\n".join(
                r[0] for r in conn.execute(sa.text("EXPLAIN " + statement), {"ref": ref}).fetchall()
            )
            assert "Seq Scan on issue_reports" not in plan, f"{ref} scans every report:\n{plan}"
            # "No Seq Scan" alone is too weak, and I had it too weak: an index
            # whose expression does NOT match the query still satisfies the
            # partial predicate `external_key IS NOT NULL`, so Postgres bitmap
            # scans the whole mirrored subset and never touches the table
            # sequentially. That reads as a pass while the key branch has
            # silently stopped being a lookup. The Index Cond is what says the
            # index was used for its KEY — and it is where the query's
            # normalization and the index's have to agree exactly.
            assert "index cond: (upper(btrim(external_key))" in plan.lower(), (
                f"{ref}: the tracker-key branch is not an index lookup — the index expression "
                f"and the query's must normalize identically:\n{plan}"
            )


def test_a_key_stored_with_stray_whitespace_is_still_reachable(repo):
    """The stored key is the TRACKER's string, byte for byte.

    `app/api/support.py::_text` checks `value.strip()` for emptiness but
    returns the original, so an inbound snapshot carrying `" TEAG-123 "`
    stores it padded. Every surface that offers the key back — the drawer, the
    CLI, `?report=` — trims what the reader hands over, so without matching
    normalization on the column the row is visible and unreachable: the one
    thing this feature promised not to be. (Devin Review.)

    Fixed on the READ side only. Canonicalizing at the write boundary is the
    deeper fix and touches code this PR does not own, plus a backfill for rows
    already stored — filed separately.
    """
    import sqlalchemy as sa

    row = _filed(repo, title="padded")
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_reports SET external_key = :k WHERE id = :id"),
            {"k": "  TEAG-777  ", "id": row["id"]},
        )

    for spelling in ("TEAG-777", "teag-777", "  TEAG-777  "):
        got = repo.get(spelling)
        assert got is not None and got["id"] == row["id"], spelling


def test_padding_does_not_smuggle_a_second_report_past_the_ambiguity_rule(repo):
    """Trimming on the column widens what collides, so the refusal has to
    widen with it — `" DUP-9 "` and `"DUP-9"` are the same key to a reader."""
    import sqlalchemy as sa

    first = _filed(repo, title="first", key="DUP-9")
    second = _filed(repo, title="second")
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_reports SET external_key = :k WHERE id = :id"),
            {"k": " DUP-9 ", "id": second["id"]},
        )
    assert repo.get("DUP-9") is None, "two rows carry it once padding is ignored"
    for row in (first, second):
        assert repo.get(row["id"])["id"] == row["id"]
