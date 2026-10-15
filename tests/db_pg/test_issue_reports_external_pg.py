"""The ``external_*`` mirror columns on ``issue_reports``/``issue_comments``.

Schema-level tests for migration ``0124_issue_reports_external``, which is
what lets an instance mirror a report to a configured external tracker and
apply that tracker's changes back. PG-side by necessity: both tables are
Postgres-only (A3 PG-first ratchet).

The one test here that is a real guard rather than a shape assertion is
:func:`test_a_second_row_for_the_same_external_comment_id_is_refused`. The
inbound endpoint deduplicates on the external comment id before inserting,
but that read and the insert are two steps, and two pushes for one ticket
can run concurrently. The partial unique index is what makes the
deduplication total rather than merely likely: the loser's transaction
aborts, the endpoint answers non-2xx, and the sender's sweep re-pushes into
a state where the read now sees the row.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def engine(pg_engine_at_head):
    return pg_engine_at_head


def _columns(engine, table: str) -> dict[str, bool]:
    """``{column_name: is_nullable}`` for one table."""
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT column_name, is_nullable FROM information_schema.columns "
                "WHERE table_name = :t AND table_schema = current_schema()"
            ),
            {"t": table},
        ).all()
    return {name: nullable == "YES" for name, nullable in rows}


def _seed_issue(engine, issue_id: str = "iss_1", owner: str = "u1") -> str:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO issue_reports (id, title, kind, status, created_by, source_surface) "
                "VALUES (:id, 't', 'bug', 'open', :owner, 'web')"
            ),
            {"id": issue_id, "owner": owner},
        )
    return issue_id


def _insert_comment(engine, *, comment_id: str, issue_id: str, external_comment_id: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO issue_comments "
                "  (id, issue_id, issue_owner_id, author_kind, body, external_comment_id) "
                "VALUES (:id, :issue_id, 'u1', 'admin', 'b', :ext)"
            ),
            {"id": comment_id, "issue_id": issue_id, "ext": external_comment_id},
        )


class TestColumns:
    def test_issue_reports_carries_every_external_column_nullable(self, engine):
        cols = _columns(engine, "issue_reports")
        for name in (
            "external_key",
            "external_filed_at",
            "external_error",
            "external_category",
            "external_updated_at",
        ):
            assert name in cols, f"{name} missing from issue_reports"
            assert cols[name] is True, f"{name} must be nullable — absence is the retry queue"

    def test_issue_comments_carries_every_external_column_nullable(self, engine):
        cols = _columns(engine, "issue_comments")
        for name in ("external_comment_id", "external_error", "author_display_name"):
            assert name in cols, f"{name} missing from issue_comments"
            assert cols[name] is True, f"{name} must be nullable"

    def test_external_updated_at_is_distinct_from_updated_at(self, engine):
        """The fence needs its OWN column, and this is why.

        ``issue_reports.updated_at`` is bumped by every LOCAL write (see
        ``IssueReportsPgRepository._update``/``add_comment``/``resolve``), so
        it measures this instance's clock and this instance's activity. The
        fence compares an EXTERNAL tracker's timestamp; reusing
        ``updated_at`` for it would mean the first local comment made
        ``updated_at`` newer than every subsequent snapshot and every push
        was ignored from then on.
        """
        cols = _columns(engine, "issue_reports")
        assert "updated_at" in cols and "external_updated_at" in cols


class TestDeduplicationIsEnforcedBySchema:
    def test_the_index_is_really_unique_and_really_partial(self, engine):
        """Pin the index's SHAPE, not just its effect.

        The duplicate-insert test below proves *an* IntegrityError fires;
        this proves it fires for the reason claimed. Without it the pair
        could pass on an index that was unique but not partial (which would
        refuse a second locally authored comment on the same issue, since
        both carry NULL) or on a constraint that happened to be inherited
        from somewhere else entirely.
        """
        with engine.connect() as conn:
            ddl = conn.execute(
                sa.text("SELECT indexdef FROM pg_indexes WHERE indexname = :n"),
                {"n": "uq_issue_comments_external_id"},
            ).scalar()

        assert ddl is not None, "uq_issue_comments_external_id is missing"
        assert "UNIQUE INDEX" in ddl, f"index is not unique: {ddl}"
        assert "external_comment_id IS NOT NULL" in ddl, f"index is not partial: {ddl}"

    def test_a_second_row_for_the_same_external_comment_id_is_refused(self, engine):
        _seed_issue(engine)
        _insert_comment(engine, comment_id="isc_1", issue_id="iss_1", external_comment_id="10234")

        with pytest.raises(sa.exc.IntegrityError):
            _insert_comment(engine, comment_id="isc_2", issue_id="iss_1", external_comment_id="10234")

    def test_the_same_external_id_on_a_different_issue_is_allowed(self, engine):
        """The id is unique PER ISSUE, not globally.

        Nothing promises two trackers (or one tracker re-keyed) cannot reuse
        an id across tickets, and a global constraint would refuse a
        perfectly good comment on an unrelated report.
        """
        _seed_issue(engine, "iss_1")
        _seed_issue(engine, "iss_2")
        _insert_comment(engine, comment_id="isc_1", issue_id="iss_1", external_comment_id="10234")
        _insert_comment(engine, comment_id="isc_2", issue_id="iss_2", external_comment_id="10234")

        with engine.connect() as conn:
            stored = conn.execute(
                sa.text("SELECT id, issue_id FROM issue_comments WHERE external_comment_id = '10234' ORDER BY id")
            ).all()
        assert [tuple(row) for row in stored] == [("isc_1", "iss_1"), ("isc_2", "iss_2")]

    def test_many_locally_authored_comments_coexist(self, engine):
        """A NULL external id is the ordinary case and must not collide.

        Every comment written in Agnes starts with no external id. A plain
        unique index would be satisfied by SQL's "NULLs are distinct" rule
        anyway, but the partial index makes that explicit rather than
        incidental, and this test fails loudly if someone later makes the
        column ``NOT NULL DEFAULT ''``.
        """
        _seed_issue(engine)
        for i in range(3):
            _insert_comment(engine, comment_id=f"isc_{i}", issue_id="iss_1", external_comment_id=None)

        with engine.connect() as conn:
            assert conn.execute(sa.text("SELECT COUNT(*) FROM issue_comments")).scalar() == 3
