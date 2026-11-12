"""Clearing a report's external-tracker link — ``POST …/unlink-external``.

The counterpart to the ``409 externally_managed`` guard
(``tests/db_pg/test_issue_resolve_externally_owned_pg.py``). That guard hands
a mirrored report's status to the tracker; without a way back, a report whose
``external_key`` was set wrongly — a sender pushing the wrong ``issue_id``, or
a tracker that no longer exists — can never be resolved on any surface, and
the only recovery is SQL against the database.

**The trap is reachable with the receiver alone**, not only once an outbound
sender ships: ``POST /api/support/changes`` maps an inbound ``issue_key`` onto
``external_key`` (``app/api/support.py::_change``), so one push is enough to
lock a report for ever.

What the unlink is, and is not: it RELEASES the report locally rather than
severing the link. A tracker that still holds the item re-asserts it on its
next push (``apply_external_change`` COALESCEs the key back on), so the worst
case of an unnecessary unlink is that it undoes itself. That is what makes an
admin-facing route defensible instead of dangerous — and it is why no
tombstone stops a re-link: that would trade this trap for a report that can
never be linked again.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

_REASON = "the support tracker was decommissioned"


pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")


def _file(client, analyst_token: str) -> dict:
    r = client.post("/api/issues", json={"title": "Tables render raw"}, headers=_auth(analyst_token))
    assert r.status_code == 201, r.text
    return r.json()


def _mirror(issue_id: str, *, key: str = "EXT-123") -> None:
    from src.repositories import issue_reports_repo

    issue_reports_repo().mark_external_filed(issue_id, external_key=key)


def _push(issue_id: str, *, key: str = "EXT-123", when: datetime, status: str = "open") -> dict:
    """Apply one inbound snapshot, the way the receiver does."""
    from src.repositories import issue_reports_repo

    return issue_reports_repo().apply_external_change(
        issue_id,
        status=status,
        external_key=key,
        external_category="Bug",
        external_updated_at=when,
        comments=[],
    )


def _row(issue_id: str) -> dict:
    from src.repositories import issue_reports_repo

    return issue_reports_repo().get(issue_id)


def _unlink(client, issue_ref: str, token: str, *, reason: str | None = _REASON):
    body = {} if reason is None else {"reason": reason}
    return client.post(f"/api/admin/issues/{issue_ref}/unlink-external", json=body, headers=_auth(token))


# ---------------------------------------------------------------------------
# The point of the feature
# ---------------------------------------------------------------------------


def test_unlinking_hands_the_report_back_to_the_local_resolve(state_backend, seeded_app_both):
    """The whole reason this route exists.

    Before it, this sequence had no ending: the report answered 409 for ever
    on REST, CLI, MCP and ``/admin/issues`` alike.
    """
    _pg_only(state_backend)
    c, admin = seeded_app_both["client"], seeded_app_both["admin_token"]
    row = _file(c, seeded_app_both["analyst_token"])
    _mirror(row["id"])

    assert c.post(f"/api/admin/issues/{row['id']}/resolve", json={}, headers=_auth(admin)).status_code == 409

    unlinked = _unlink(c, row["id"], admin)
    assert unlinked.status_code == 200, unlinked.text
    assert unlinked.json()["external_key"] is None

    resolved = c.post(f"/api/admin/issues/{row['id']}/resolve", json={"resolution_note": "fixed"}, headers=_auth(admin))
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"


def test_the_response_names_the_key_it_cleared(state_backend, seeded_app_both):
    """An admin unlinking the wrong report must be able to see what they
    released, and the row itself no longer carries it."""
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _mirror(row["id"], key="EXT-999")

    body = _unlink(c, row["id"], seeded_app_both["admin_token"]).json()

    assert body["cleared_external_key"] == "EXT-999"
    assert body["external_key"] is None


def test_the_whole_external_linkage_is_cleared_including_the_fence(state_backend, seeded_app_both):
    """Every ``external_*`` column on the report goes, not just the key.

    The fence (``external_updated_at``) matters most. Left behind, a snapshot
    timestamp from the link that was just removed keeps refusing every later
    one that is not newer than it — the same "stuck for ever" failure the
    unlink exists to end, one layer down.
    """
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _push(row["id"], when=datetime(2026, 9, 17, 12, 0, tzinfo=UTC))

    before = _row(row["id"])
    assert before["external_key"] and before["external_updated_at"] and before["external_category"]

    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 200

    after = _row(row["id"])
    for column in ("external_key", "external_filed_at", "external_updated_at", "external_error", "external_category"):
        assert after[column] is None, f"{column} survived the unlink"


def test_an_older_snapshot_applies_again_once_the_fence_is_cleared(state_backend, seeded_app_both):
    """Proves the cleared fence is not merely cosmetic.

    A tracker's hourly sweep re-pushes the snapshot it already holds, which
    is by definition not newer than the one that was applied. With the fence
    left in place that push is rejected as stale for ever and the report
    never re-links; the whole self-healing argument for this route depends on
    it landing.
    """
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    snapshot_at = datetime(2026, 9, 17, 12, 0, tzinfo=UTC)
    _push(row["id"], when=snapshot_at)

    assert _push(row["id"], when=snapshot_at)["reason"] == "stale", "sanity: the fence refuses a re-push"

    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 200

    assert _push(row["id"], when=snapshot_at)["applied"] is True


def test_a_live_tracker_re_links_on_its_next_push(state_backend, seeded_app_both):
    """Accepted behaviour, pinned so it is a decision and not a surprise.

    An unlink releases the report; it does not tell the tracker to let go. If
    the tracker still holds the item its next snapshot re-asserts ownership.
    A tombstone refusing that would swap this trap for a worse one — a report
    that can never be linked again — so the re-link is deliberate.
    """
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _mirror(row["id"])
    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 200

    _push(row["id"], when=datetime(2026, 9, 18, 9, 0, tzinfo=UTC))

    assert _row(row["id"])["external_key"] == "EXT-123"


# ---------------------------------------------------------------------------
# Guards — the parts that stop real damage
# ---------------------------------------------------------------------------


def test_a_non_admin_cannot_unlink(state_backend, seeded_app_both):
    """Handing a report's status back to the local Resolve is an admin act.

    Checked before anything else, so a non-admin cannot even learn whether
    the id exists.
    """
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _mirror(row["id"])

    # The reporter of the report, i.e. the strongest non-admin claim to it.
    r = _unlink(c, row["id"], seeded_app_both["analyst_token"])

    assert r.status_code == 403
    assert _row(row["id"])["external_key"] == "EXT-123"


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_a_missing_or_blank_reason_is_refused(state_backend, seeded_app_both, reason):
    """The reason is what makes the unlink deliberate rather than a
    convenience, and it is the only thing the audit row can say about WHY."""
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _mirror(row["id"])

    r = _unlink(c, row["id"], seeded_app_both["admin_token"], reason=reason)

    assert r.status_code in (400, 422)
    assert _row(row["id"])["external_key"] == "EXT-123", "a refused unlink must not have cleared anything"


def test_a_report_with_no_link_is_a_409_and_changes_nothing(state_backend, seeded_app_both):
    """Not a silent 200.

    A no-op success would write an audit row claiming an unlink that cleared
    nothing, which is exactly the kind of entry that makes an audit trail
    unreadable later.
    """
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])

    r = _unlink(c, row["id"], seeded_app_both["admin_token"])

    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "not_externally_managed"


def test_an_unknown_id_is_404_not_409(state_backend, seeded_app_both):
    _pg_only(state_backend)
    r = _unlink(seeded_app_both["client"], "iss_nope", seeded_app_both["admin_token"])

    assert r.status_code == 404 and r.json()["detail"]["error"] == "issue_not_found"


def test_unlinking_leaves_status_and_resolution_alone(state_backend, seeded_app_both):
    """Unlink and resolve are two deliberate acts, not one.

    A report the tracker resolved keeps that status when it is released; the
    admin decides separately whether the local queue agrees.
    """
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _push(row["id"], when=datetime(2026, 9, 17, 12, 0, tzinfo=UTC), status="resolved")
    assert _row(row["id"])["status"] == "resolved"

    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 200

    after = _row(row["id"])
    assert after["status"] == "resolved"
    assert after["resolved_at"] is not None


def test_a_report_the_tracker_resolved_by_name_still_relinks_after_an_unlink(state_backend, seeded_app_both):
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _mirror(row["id"])
    issue_reports_repo().apply_external_change(
        row["id"],
        status="resolved",
        external_key="EXT-123",
        external_category="Bug",
        external_updated_at=datetime(2026, 9, 17, 12, 0, tzinfo=UTC),
        comments=[],
        resolved_by="Jane Agent",
    )
    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 200
    assert _row(row["id"])["resolved_by"] == "Jane Agent"

    relinked = _push(row["id"], when=datetime(2026, 9, 18, 9, 0, tzinfo=UTC), status="resolved")

    assert relinked["applied"] is True
    assert _row(row["id"])["external_key"] == "EXT-123"


def test_unlinking_does_not_touch_the_comment_thread(state_backend, seeded_app_both):
    """Scope. Repairing a thread merged onto the wrong report is a different
    repair; clearing ``external_comment_id`` here would orphan comments the
    tracker still owns and re-arm them for sending."""
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    issue_reports_repo().apply_external_change(
        row["id"],
        status="open",
        external_key="EXT-123",
        external_category=None,
        external_updated_at=datetime(2026, 9, 17, 12, 0, tzinfo=UTC),
        comments=[
            {
                "id": "ext-c-1",
                "body": "Looking into it.",
                "author_kind": "admin",
                "author_display_name": "Support",
                "created_at": datetime(2026, 9, 17, 12, 1, tzinfo=UTC),
            }
        ],
    )

    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 200

    comments = issue_reports_repo().list_comments(row["id"])
    assert [cm["external_comment_id"] for cm in comments] == ["ext-c-1"]


def test_the_unlink_is_on_the_audit_trail_with_the_key_and_the_reason(state_backend, seeded_app_both):
    _pg_only(state_backend)
    from src.repositories import audit_repo

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _mirror(row["id"], key="EXT-777")

    assert _unlink(c, row["id"], seeded_app_both["admin_token"], reason=_REASON).status_code == 200

    rows, _cursor = audit_repo().query(action="issue.external_unlinked", limit=50)
    mine = [r for r in rows if r.get("resource") == row["id"]]
    assert len(mine) == 1, "exactly one row for one unlink"
    params = mine[0].get("params") or {}
    if isinstance(params, str):
        import json

        params = json.loads(params)
    assert params.get("external_key") == "EXT-777"
    assert params.get("reason") == _REASON


def test_a_refused_unlink_writes_no_audit_row(state_backend, seeded_app_both):
    """A 409 means nothing was released, and the trail must say so by being
    silent rather than by carrying an entry that cleared nothing."""
    _pg_only(state_backend)
    from src.repositories import audit_repo

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])

    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 409

    rows, _cursor = audit_repo().query(action="issue.external_unlinked", limit=50)
    assert [r for r in rows if r.get("resource") == row["id"]] == []


# ---------------------------------------------------------------------------
# The repository contract, driven directly
# ---------------------------------------------------------------------------


def test_the_repository_refuses_an_unlinked_report_itself(state_backend, seeded_app_both):
    """The decision lives in the repository, not only in the handler — same
    reasoning as ``resolve()``'s guard, and what keeps a second caller (a
    future worker, another surface) from clearing by accident."""
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo
    from src.repositories.issue_reports_pg import IssueNotExternallyManaged

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])

    with pytest.raises(IssueNotExternallyManaged):
        issue_reports_repo().clear_external_link(row["id"])


def test_the_repository_returns_none_for_an_unknown_id(state_backend, seeded_app_both):
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo

    assert issue_reports_repo().clear_external_link("iss_nope") is None


def test_the_second_unlink_of_one_report_is_refused(state_backend, seeded_app_both):
    """Two admins racing on the same stuck report: one releases it, the other
    is told nothing was left to release rather than both reporting success."""
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo
    from src.repositories.issue_reports_pg import IssueNotExternallyManaged

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    _mirror(row["id"])
    repo = issue_reports_repo()

    assert repo.clear_external_link(row["id"])["cleared_external_key"] == "EXT-123"
    with pytest.raises(IssueNotExternallyManaged):
        repo.clear_external_link(row["id"])


def test_a_number_reference_works_like_the_id(state_backend, seeded_app_both):
    """``#42`` / ``42`` / ``iss_…`` are interchangeable on every other issue
    surface; a recovery route that only took the opaque id would be the one
    place an admin has to go looking it up."""
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _mirror(row["id"])

    r = _unlink(c, str(row["number"]), seeded_app_both["admin_token"])

    assert r.status_code == 200
    assert _row(row["id"])["external_key"] is None


def test_the_fence_is_cleared_far_enough_that_a_past_snapshot_lands(state_backend, seeded_app_both):
    """A sender bug that stamped a FUTURE timestamp is the worst version of
    the trap: even a correct later snapshot is refused as stale."""
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    far_future = datetime.now(UTC) + timedelta(days=3650)
    _push(row["id"], when=far_future)

    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 200

    assert _push(row["id"], when=datetime.now(UTC))["applied"] is True


# ---------------------------------------------------------------------------
# Edges found in review of this change
# ---------------------------------------------------------------------------


def test_an_empty_string_key_is_cleared_rather_than_refused(state_backend, seeded_app_both):
    """`''` is externally managed to `resolve()` and must be to the unlink too.

    `resolve()`'s guard is `external_key IS NULL`, so an empty string refuses
    the local Resolve exactly as a real key does. If the unlink treated it as
    "nothing to clear" the report would be stuck with the one route that can
    free it refusing to — this feature's own trap, reappearing at the edge.

    **No writer in the app can produce this state any more** — the receiver
    normalises a blank `issue_key` to NULL (`app/api/support.py::_text`) and
    `mark_external_filed` now refuses one outright. That is why the row is
    staged with direct SQL rather than through the repository: the recovery
    has to hold for a state that arrives some other way — a restored backup,
    a migration, a future writer, somebody's psql session — and a test that
    could only reach it through a writer would quietly retire the moment that
    writer was guarded. Defence in depth, not a dead test.
    """
    _pg_only(state_backend)
    import sqlalchemy as sa

    from src.db_pg import get_engine

    c, admin = seeded_app_both["client"], seeded_app_both["admin_token"]
    row = _file(c, seeded_app_both["analyst_token"])
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_reports SET external_key = '' WHERE id = :id"), {"id": row["id"]})

    # The premise: an empty key really does lock the local Resolve.
    assert c.post(f"/api/admin/issues/{row['id']}/resolve", json={}, headers=_auth(admin)).status_code == 409

    unlinked = _unlink(c, row["id"], admin)
    assert unlinked.status_code == 200, unlinked.text
    assert _row(row["id"])["external_key"] is None
    assert c.post(f"/api/admin/issues/{row['id']}/resolve", json={}, headers=_auth(admin)).status_code == 200


def test_the_conflict_hint_does_not_send_a_resolved_report_to_resolve(state_backend, seeded_app_both):
    """An unlink leaves the status alone, so a report the tracker already
    resolved stays resolved. Naming Resolve in the hint would walk its admin
    into a second 409 (`already_resolved`) on the report they came to
    understand."""
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _push(row["id"], when=datetime(2026, 9, 17, 12, 0, tzinfo=UTC), status="resolved")
    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 200

    # Now unlinked AND resolved — the state that produced the bad hint.
    again = _unlink(c, row["id"], seeded_app_both["admin_token"])

    assert again.status_code == 409
    assert "agnes admin issue resolve" not in (again.json()["detail"].get("hint") or "")


def test_the_conflict_hint_still_names_resolve_for_an_open_report(state_backend, seeded_app_both):
    """The other half — the hint must not go silent for the case it helps."""
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])

    r = _unlink(c, row["id"], seeded_app_both["admin_token"])

    assert r.status_code == 409
    assert "agnes admin issue resolve" in r.json()["detail"]["hint"]


def test_the_conflict_hint_comes_from_the_status_read_under_the_lock(state_backend, seeded_app_both, monkeypatch):
    """The handler must not look the status up for itself.

    `row` is read before the clear, so a concurrent local Resolve can close
    the report in between — but re-reading in the handler is no better, since
    that Resolve can just as easily land AFTER the re-read. Only the value
    read under `clear_external_link`'s row lock is not racing anything.

    Staged rather than raced, and this test claims no more than that: the
    exception carries `status="resolved"` while every row the handler could
    read for itself still says `open`. A handler that consulted the database
    would produce the Resolve hint; one that trusts the exception cannot.
    """
    _pg_only(state_backend)
    from src.repositories.issue_reports_pg import IssueNotExternallyManaged, IssueReportsPgRepository

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])

    def _refuse_with_a_resolved_status(self, issue_id: str):
        raise IssueNotExternallyManaged(issue_id, status="resolved")

    monkeypatch.setattr(IssueReportsPgRepository, "clear_external_link", _refuse_with_a_resolved_status)

    r = _unlink(c, row["id"], seeded_app_both["admin_token"])

    assert r.status_code == 409
    assert _row(row["id"])["status"] == "open", "the stored row still says open — only the exception says otherwise"
    assert "agnes admin issue resolve" not in (r.json()["detail"].get("hint") or "")


def test_the_refusal_carries_the_status_from_inside_the_transaction(state_backend, seeded_app_both):
    """The repository half of the same contract, driven directly."""
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo
    from src.repositories.issue_reports_pg import IssueNotExternallyManaged

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    repo = issue_reports_repo()

    with pytest.raises(IssueNotExternallyManaged) as open_refusal:
        repo.clear_external_link(row["id"])
    assert open_refusal.value.status == "open"

    repo.resolve(row["id"], resolved_by="admin@example.com", resolution_note="fixed")
    with pytest.raises(IssueNotExternallyManaged) as resolved_refusal:
        repo.clear_external_link(row["id"])
    assert resolved_refusal.value.status == "resolved"


def test_a_permanently_failed_report_can_be_released_too(state_backend, seeded_app_both):
    """`external_error` is documented as clearable so one misclassified
    failure cannot strand a report for ever — but such a report never got an
    `external_key`, so keying the unlink on the key alone would refuse
    exactly the rows that most need releasing.

    The scenario is ordinary: a mistyped intake URL stamps a backlog, the
    operator fixes the URL, and every stamped report needs a way back into
    the queue that is not raw SQL.
    """
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    issue_reports_repo().mark_external_error(row["id"], error="400 invalid_payload")

    released = _unlink(c, row["id"], seeded_app_both["admin_token"])

    assert released.status_code == 200, released.text
    assert _row(row["id"])["external_error"] is None
    assert released.json()["cleared_external_key"] is None, "there was never a key, only an error"


def test_a_report_with_neither_a_key_nor_an_error_is_still_409(state_backend, seeded_app_both):
    """Widening the unlink must not turn it into a no-op success on a report
    nothing is holding."""
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])

    r = _unlink(c, row["id"], seeded_app_both["admin_token"])

    assert r.status_code == 409 and r.json()["detail"]["error"] == "not_externally_managed"


def test_unlinking_releases_the_reports_stranded_comments_too(state_backend, seeded_app_both):
    """A comment stamped permanently had no route back before this.

    `mark_comment_external_error` is documented as clearable for the same
    reason the report-level stamp is — one misclassified failure must not
    strand a reply for ever — but the unlink cleared report columns only and
    nothing else wrote that column at all. The promise was real and the route
    was missing, so recovery meant SQL.

    The operator is here because the LINK was wrong, and the failures recorded
    against this thread were recorded through that same wrong link, so
    releasing the report without its conversation releases half the damage.
    """
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    repo = issue_reports_repo()
    row = _file(c, token)
    repo.mark_external_filed(row["id"], external_key="SUP-7")
    stranded = c.post(f"/api/issues/{row['id']}/comments", json={"body": "hi"}, headers=_auth(token)).json()
    repo.mark_comment_external_error(stranded["id"], error="404 no_such_issue")

    released = _unlink(c, row["id"], seeded_app_both["admin_token"])

    assert released.status_code == 200, released.text
    assert released.json()["released_comments"] == 1
    assert repo.list_comments(row["id"])[0]["external_error"] is None, "the thread is still stranded"


def test_unlinking_keeps_the_echo_guard_on_comments_already_sent(state_backend, seeded_app_both):
    """Releasing the failure stamp must not release the delivery marker.

    `external_comment_id` is what stops the next inbound push re-importing a
    comment this instance sent. Clearing it here would re-send comments the
    tracker already holds and the reporter would read their own words twice —
    which is exactly why `_EXTERNAL_COLUMNS` leaves it out on the report side.
    """
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    repo = issue_reports_repo()
    row = _file(c, token)
    repo.mark_external_filed(row["id"], external_key="SUP-7")
    delivered = c.post(f"/api/issues/{row['id']}/comments", json={"body": "sent"}, headers=_auth(token)).json()
    repo.mark_comment_external(delivered["id"], external_comment_id="120388")

    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 200

    assert repo.list_comments(row["id"])[0]["external_comment_id"] == "120388", "the echo guard was dropped"


def test_unlinking_an_open_report_returns_it_to_the_send_queue(state_backend, seeded_app_both):
    """The interaction the sender creates, pinned as intended behaviour.

    Clearing the key returns an open post-cutover report to the outbound
    queue, so the next tick files it again. That is this endpoint's documented
    "an unnecessary unlink undoes itself", arriving from the other direction —
    the tracker keys idempotency on the Agnes issue id, which the unlink does
    not change, so the send is answered as a replay carrying the ORIGINAL key
    rather than raising a second ticket.

    It is pinned rather than prevented because the merged contract for this
    route is release-not-tombstone: "nothing tombstones the report against a
    re-link". Suppressing the refile would make the endpoint mean something
    else. The one case that genuinely differs — a tracker that no longer holds
    the idempotency record — is answered by turning the mirror off, and is
    documented on the route.
    """
    _pg_only(state_backend)
    from datetime import UTC, datetime, timedelta

    from src.repositories import issue_reports_repo

    c = seeded_app_both["client"]
    r = issue_reports_repo()
    row = _file(c, seeded_app_both["analyst_token"])
    r.mark_external_filed(row["id"], external_key="SUP-7")
    since = datetime.now(UTC) - timedelta(days=7)
    assert row["id"] not in [x["id"] for x in r.list_pending_reports(cutover_at=since, limit=50)], (
        "a filed report is out of the queue"
    )

    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 200

    assert row["id"] in [x["id"] for x in r.list_pending_reports(cutover_at=since, limit=50)]


def test_unlinking_a_resolved_report_does_not_refile_it(state_backend, seeded_app_both):
    """The limit on the above, and the case that would actually be wrong.

    `list_pending_reports` excludes a locally resolved report, so releasing one
    hands its status back to Agnes without handing it straight to the tracker
    again. Filing a closed report would raise a ticket for it, mail the
    reporter, and let the next snapshot reopen it.
    """
    _pg_only(state_backend)
    from datetime import UTC, datetime, timedelta

    from src.repositories import issue_reports_repo

    c = seeded_app_both["client"]
    r = issue_reports_repo()
    row = _file(c, seeded_app_both["analyst_token"])
    r.mark_external_error(row["id"], error="422 unprocessable")
    resolved = c.post(
        f"/api/admin/issues/{row['id']}/resolve",
        json={"resolution_note": "handled by hand"},
        headers=_auth(seeded_app_both["admin_token"]),
    )
    assert resolved.status_code == 200, resolved.text

    assert _unlink(c, row["id"], seeded_app_both["admin_token"]).status_code == 200

    since = datetime.now(UTC) - timedelta(days=7)
    assert row["id"] not in [x["id"] for x in r.list_pending_reports(cutover_at=since, limit=50)]
