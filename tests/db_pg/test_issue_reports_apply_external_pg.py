"""``IssueReportsPgRepository.apply_external_change`` — the inbound apply.

One method, one transaction, and four properties that each exist because
getting them wrong is silent rather than loud:

* **The fence.** A change whose ``updated_at`` is not newer than the stored
  one is ignored whole. Two events on one ticket in the same second produce
  two independent snapshots racing each other, and the sender deliberately
  keeps no state to order them with, so the receiver is the only side that
  can. Without it the older snapshot landing second walks ``status`` and
  ``external_category`` backwards until the next sweep corrects them.
* **Deduplication on the external comment id.** The payload carries the full
  external thread, not a delta, which is what makes it self-healing. A
  re-push must insert nothing.
* **``issue_owner_id`` on every inserted comment.** It is denormalized from
  ``issue_reports.created_by`` so the internal table can row-filter without a
  join (``connectors/internal/access.py``). Miss it and the reporter cannot
  see the reply written for them.
* **Author kind verbatim.** The sender classifies identity-first, because on
  an instance whose reporter holds a staff account a local guess would label
  that reporter's own emailed reply as support in their own thread.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Deliberately in the PAST rather than "now" or later. One test asserts that
#: a local write pushes ``updated_at`` beyond the external timestamp, which is
#: only true of an external timestamp that has already happened — and a real
#: one always has, since it records something the tracker did before telling
#: us about it.
T0 = datetime(2026, 9, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def repo(pg_engine_at_head):
    from src.repositories.issue_reports_pg import IssueReportsPgRepository

    return IssueReportsPgRepository(pg_engine_at_head)


@pytest.fixture
def issue(repo):
    return repo.create(
        title="Tables render raw",
        body=None,
        kind="bug",
        created_by="u1",
        created_by_email="analyst@example.com",
        source_surface="web",
        page_url=None,
        context=None,
    )


def _comment(ext_id: str, *, kind: str = "admin", body: str = "we are on it", at: datetime = T0) -> dict:
    return {
        "id": ext_id,
        "body": body,
        "author_kind": kind,
        "author_display_name": "Support Person (Agnes Support)",
        "created_at": at,
    }


class TestTheFence:
    def test_a_first_change_applies(self, repo, issue):
        result = repo.apply_external_change(
            issue["id"], status="resolved", external_category="Technical issues", external_updated_at=T0, comments=[]
        )
        assert result["applied"] is True

        row = repo.get(issue["id"])
        assert row["status"] == "resolved"
        assert row["external_category"] == "Technical issues"
        assert row["external_updated_at"] == T0

    def test_an_older_change_is_ignored_whole(self, repo, issue):
        repo.apply_external_change(
            issue["id"], status="resolved", external_category="Technical issues", external_updated_at=T0, comments=[]
        )

        result = repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0 - timedelta(seconds=1),
            comments=[_comment("999")],
        )

        assert result["applied"] is False and result["reason"] == "stale"
        row = repo.get(issue["id"])
        assert row["status"] == "resolved", "an older snapshot walked status backwards"
        assert row["external_category"] == "Technical issues"
        assert repo.list_comments(issue["id"]) == [], "an ignored change still inserted its comments"

    def test_an_equal_timestamp_is_ignored(self, repo, issue):
        """NOT newer, so not applied. Re-pushing an unchanged ticket is the
        sweep's normal behaviour and must be a no-op."""
        repo.apply_external_change(
            issue["id"], status="resolved", external_category=None, external_updated_at=T0, comments=[]
        )
        result = repo.apply_external_change(
            issue["id"], status="open", external_category=None, external_updated_at=T0, comments=[]
        )

        assert result["applied"] is False and result["reason"] == "stale"
        assert repo.get(issue["id"])["status"] == "resolved"

    def test_a_newer_change_applies_over_an_older_one(self, repo, issue):
        repo.apply_external_change(
            issue["id"], status="resolved", external_category=None, external_updated_at=T0, comments=[]
        )
        result = repo.apply_external_change(
            issue["id"],
            status="open",
            external_category="Data question",
            external_updated_at=T0 + timedelta(seconds=1),
            comments=[],
        )

        assert result["applied"] is True
        row = repo.get(issue["id"])
        assert row["status"] == "open" and row["external_category"] == "Data question"

    def test_the_local_updated_at_does_not_hold_the_fence(self, repo, issue):
        """The reason ``external_updated_at`` exists at all.

        A local comment bumps ``issue_reports.updated_at`` to now, which is
        far ahead of the external timestamp. If the fence read that column
        the next inbound change would be ignored and the thread would stop
        syncing from the reporter's first reply onwards.
        """
        repo.add_comment(issue["id"], author_id="u1", author_email=None, author_kind="reporter", body="any news?")
        assert repo.get(issue["id"])["updated_at"] > T0

        result = repo.apply_external_change(
            issue["id"], status="resolved", external_category=None, external_updated_at=T0, comments=[]
        )
        assert result["applied"] is True

    def test_an_unknown_issue_is_reported_as_such(self, repo):
        result = repo.apply_external_change(
            "iss_nope", status="open", external_category=None, external_updated_at=T0, comments=[]
        )
        assert result["applied"] is False and result["reason"] == "unknown_issue"


class TestComments:
    def test_a_comment_is_inserted_with_its_external_id_and_owner(self, repo, issue):
        repo.apply_external_change(
            issue["id"], status="open", external_category=None, external_updated_at=T0, comments=[_comment("10234")]
        )

        rows = repo.list_comments(issue["id"])
        assert len(rows) == 1
        assert rows[0]["external_comment_id"] == "10234"
        assert rows[0]["issue_owner_id"] == "u1"
        assert rows[0]["author_display_name"] == "Support Person (Agnes Support)"

    def test_only_newly_inserted_support_comments_are_returned(self, repo, issue):
        first = repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0,
            comments=[_comment("1", kind="support"), _comment("2", kind="reporter")],
        )
        again = repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0 + timedelta(seconds=1),
            comments=[_comment("1", kind="support"), _comment("2", kind="reporter"), _comment("3", kind="support")],
        )
        stale = repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0,
            comments=[_comment("4", kind="support")],
        )

        assert first["last_new_support_comment_id"] == "1"
        assert again["last_new_support_comment_id"] == "3"
        assert stale["last_new_support_comment_id"] is None

    def test_author_kind_is_taken_verbatim(self, repo, issue):
        """Never re-derived. The sender classifies identity-first."""
        repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0,
            comments=[_comment("1", kind="reporter"), _comment("2", kind="admin")],
        )

        kinds = {c["external_comment_id"]: c["author_kind"] for c in repo.list_comments(issue["id"])}
        assert kinds == {"1": "reporter", "2": "admin"}

    def test_re_pushing_the_same_thread_inserts_nothing(self, repo, issue):
        thread = [_comment("10234"), _comment("10235", at=T0 + timedelta(minutes=1))]
        repo.apply_external_change(
            issue["id"], status="open", external_category=None, external_updated_at=T0, comments=thread
        )

        result = repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0 + timedelta(seconds=1),
            comments=thread,
        )

        assert result["comments_added"] == 0
        assert len(repo.list_comments(issue["id"])) == 2

    def test_a_grown_thread_inserts_only_what_is_new(self, repo, issue):
        repo.apply_external_change(
            issue["id"], status="open", external_category=None, external_updated_at=T0, comments=[_comment("10234")]
        )

        result = repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0 + timedelta(seconds=1),
            comments=[_comment("10234"), _comment("10235", at=T0 + timedelta(minutes=1))],
        )

        assert result["comments_added"] == 1
        assert [c["external_comment_id"] for c in repo.list_comments(issue["id"])] == ["10234", "10235"]

    def test_a_comment_agnes_sent_is_not_re_imported(self, repo, issue):
        """Echo prevention. A comment Agnes posted carries the id the tracker
        gave it, so the thread it comes back in skips it — authorship cannot
        do this job, because both reply channels produce reporter comments."""
        local = repo.add_comment(
            issue["id"], author_id="u1", author_email="analyst@example.com", author_kind="reporter", body="mine"
        )
        repo.mark_comment_external(local["id"], external_comment_id="10234")

        result = repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0,
            comments=[_comment("10234", kind="reporter", body="mine")],
        )

        assert result["comments_added"] == 0
        assert len(repo.list_comments(issue["id"])) == 1

    def test_the_thread_keeps_the_external_created_at(self, repo, issue):
        """Ordering, not decoration.

        ``list_comments`` sorts on ``created_at``. Stamping an inbound
        comment with ``current_timestamp`` would put a reply written an hour
        ago after one written a minute ago, and the thread would read out of
        order for ever.
        """
        earlier = T0 - timedelta(hours=1)
        repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0,
            comments=[_comment("late", at=T0), _comment("early", at=earlier)],
        )

        assert [c["external_comment_id"] for c in repo.list_comments(issue["id"])] == ["early", "late"]

    def test_inserting_a_comment_bumps_last_activity(self, repo, issue):
        before = repo.get(issue["id"])["last_activity_at"]
        repo.apply_external_change(
            issue["id"], status="open", external_category=None, external_updated_at=T0, comments=[_comment("10234")]
        )
        assert repo.get(issue["id"])["last_activity_at"] > before


class TestTheExternalKey:
    def test_a_key_on_the_snapshot_is_stored(self, repo, issue):
        repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0,
            comments=[],
            external_key="EXT-123",
        )
        assert repo.get(issue["id"])["external_key"] == "EXT-123"

    def test_a_snapshot_without_a_key_does_not_erase_one(self, repo, issue):
        """COALESCE, not assignment.

        The key is written once when the report is filed and never changes.
        A snapshot that omits it must leave it alone — clearing it would
        hand the report's status back to the local Resolve, which is exactly
        the state the 409 exists to prevent.
        """
        repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0,
            comments=[],
            external_key="EXT-123",
        )
        repo.apply_external_change(
            issue["id"],
            status="resolved",
            external_category=None,
            external_updated_at=T0 + timedelta(minutes=1),
            comments=[],
        )
        assert repo.get(issue["id"])["external_key"] == "EXT-123"

    def test_a_push_of_a_second_ticket_does_not_relink_a_filed_report(self, repo, issue):
        assert repo.mark_external_filed(issue["id"], external_key="SUP-1") is True

        outcome = repo.apply_external_change(
            issue["id"],
            status="resolved",
            external_category=None,
            external_updated_at=T0,
            comments=[_comment("120771")],
            external_key="SUP-2",
        )

        row = repo.get(issue["id"])
        assert (row["external_key"], row["status"]) == ("SUP-1", "open")
        assert (outcome["applied"], outcome["reason"]) == (False, "other_ticket")
        assert repo.list_comments(issue["id"]) == []


class TestResolutionBookkeeping:
    def test_resolving_stamps_resolved_at_from_the_external_timestamp(self, repo, issue):
        repo.apply_external_change(
            issue["id"], status="resolved", external_category=None, external_updated_at=T0, comments=[]
        )

        row = repo.get(issue["id"])
        assert row["resolved_at"] == T0
        assert row["resolved_by"] is None, "the payload names nobody; inventing a resolver would be a lie"

    def test_reopening_clears_the_resolution(self, repo, issue):
        repo.apply_external_change(
            issue["id"], status="resolved", external_category=None, external_updated_at=T0, comments=[]
        )
        repo.apply_external_change(
            issue["id"],
            status="open",
            external_category=None,
            external_updated_at=T0 + timedelta(minutes=5),
            comments=[],
        )

        row = repo.get(issue["id"])
        assert row["status"] == "open" and row["resolved_at"] is None

    def test_a_second_resolved_snapshot_keeps_the_first_resolution_time(self, repo, issue):
        """The ticket was resolved once. A later snapshot that still says
        resolved is the same resolution, not a new one."""
        repo.apply_external_change(
            issue["id"], status="resolved", external_category=None, external_updated_at=T0, comments=[]
        )
        repo.apply_external_change(
            issue["id"],
            status="resolved",
            external_category="Technical issues",
            external_updated_at=T0 + timedelta(minutes=5),
            comments=[],
        )

        assert repo.get(issue["id"])["resolved_at"] == T0

    def test_the_trackers_resolver_keeps_its_first_name_until_the_report_reopens(self, repo, issue):
        def push(minutes: int, status: str, resolved_by: str | None = None):
            repo.apply_external_change(
                issue["id"],
                status=status,
                external_category=None,
                external_updated_at=T0 + timedelta(minutes=minutes),
                comments=[],
                resolved_by=resolved_by,
            )
            return repo.get(issue["id"])["resolved_by"]

        assert push(0, "resolved") is None
        assert push(1, "resolved", "Jane Agent") == "Jane Agent"
        assert push(2, "resolved", "Automation") == "Jane Agent"
        assert push(3, "resolved") == "Jane Agent"
        assert push(4, "open", "Automation") is None
        assert push(5, "resolved", "Automation") == "Automation"


class TestActivityAndResolutionBookkeeping:
    """Devin review on #2611 — three fields the apply was leaving stale."""

    def test_a_status_only_change_bumps_last_activity(self, repo, issue):
        """The queue orders on ``last_activity_at``.

        A resolve or reopen carrying no comment is still activity — local
        ``resolve()`` treats it as such — so without this the report stays
        buried at its old queue position and the detail view reports the
        wrong "last activity".
        """
        before = repo.get(issue["id"])["last_activity_at"]

        repo.apply_external_change(
            issue["id"], status="resolved", external_category=None, external_updated_at=T0, comments=[]
        )

        assert repo.get(issue["id"])["last_activity_at"] > before

    def test_a_metadata_only_refresh_leaves_last_activity_alone(self, repo, issue):
        """The other half, and the reason this is not just "always bump".

        The sweep re-pushes recent tickets every run. If an unchanged
        snapshot bumped activity, every mirrored report would float to the
        top of the queue hourly and the ordering would carry no information.
        """
        repo.apply_external_change(
            issue["id"], status="open", external_category=None, external_updated_at=T0, comments=[]
        )
        settled = repo.get(issue["id"])["last_activity_at"]

        repo.apply_external_change(
            issue["id"],
            status="open",
            external_category="Technical issues",
            external_updated_at=T0 + timedelta(minutes=5),
            comments=[],
        )

        assert repo.get(issue["id"])["last_activity_at"] == settled

    @pytest.mark.parametrize(
        ("status", "note"),
        [("open", None), ("resolved", "fixed in version 1")],
        ids=["reopen-clears-it", "resolved-keeps-it"],
    )
    def test_only_a_reopen_clears_the_resolution_note(self, repo, issue, pg_engine_at_head, status, note):
        repo.resolve(issue["id"], resolved_by="admin@example.com", resolution_note="fixed in version 1")
        with pg_engine_at_head.begin() as conn:
            conn.execute(
                sa.text("UPDATE issue_reports SET external_key = 'EXT-123' WHERE id = :id"), {"id": issue["id"]}
            )

        repo.apply_external_change(
            issue["id"], status=status, external_category=None, external_updated_at=T0, comments=[]
        )

        assert repo.get(issue["id"])["resolution_note"] == note


class TestAtomicity:
    def test_a_bad_comment_rolls_back_the_whole_change(self, repo, issue):
        """Applied-before-200 is only true if it is all-or-nothing.

        A partial apply that still answered 200 would lose the rest of the
        change silently, because the sender treats 200 as durable and never
        re-pushes what it thinks landed.
        """
        with pytest.raises(sa.exc.DataError):
            repo.apply_external_change(
                issue["id"],
                status="open",
                external_category=None,
                external_updated_at=T0,
                comments=[_comment("ok"), {**_comment("bad"), "created_at": "not-a-timestamp"}],
            )

        row = repo.get(issue["id"])
        assert row["external_updated_at"] is None, "the fence advanced on a change that did not apply"
        assert repo.list_comments(issue["id"]) == []
