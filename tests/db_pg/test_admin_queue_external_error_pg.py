"""The admin queue carries the parked stamp, so ``/admin/issues`` can show it.

``external_error`` is the stamp the outbound sender puts on a report it will
not retry. Nothing clears it on its own, so a report parked by a
misclassified failure stays out of the send queue until a human acts — and
the human's only view of the estate is ``GET /api/admin/issues``. If that
envelope stops carrying the column, the page goes quiet rather than wrong:
every parked report renders as an ordinary open one and the operator has no
signal at all.

The route the page clears through, and everything it releases, is tested in
``test_issue_external_unlink_pg.py``. The browser half — the marker, the
verbatim error text, and the required reason — is in
``tests/test_admin_issues_external_clear.py``.
"""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")


def _file(client, analyst_token: str) -> dict:
    r = client.post("/api/issues", json={"title": "Tables render raw"}, headers=_auth(analyst_token))
    assert r.status_code == 201, r.text
    return r.json()


def _queue_row(client, admin_token: str, issue_id: str, *, status: str = "open") -> dict | None:
    r = client.get(f"/api/admin/issues?status={status}&limit=200", headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    return next((row for row in r.json()["data"] if row["id"] == issue_id), None)


_ERROR = "422 unsupported_kind from support intake"


def test_the_queue_carries_the_stamp_and_the_trackers_own_words(state_backend, seeded_app_both):
    """Verbatim, not a flag and not a paraphrase.

    The text is the tracker's own refusal (``support_sender._classify``
    builds it as ``"<status> <code> from support intake"``). A boolean would
    tell the operator that something is wrong and nothing about what to fix;
    a paraphrase is how they end up fixing the wrong thing.
    """
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    issue_reports_repo().mark_external_error(row["id"], error=_ERROR)

    parked = _queue_row(c, seeded_app_both["admin_token"], row["id"])

    assert parked is not None, "a parked report must still be in the open queue"
    assert parked["external_error"] == _ERROR
    assert parked["status"] == "open", "the stamp is about delivery, not about the report being done"


def test_a_report_nothing_parked_carries_no_stamp(state_backend, seeded_app_both):
    """The negative half: the marker must not fire on every row."""
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])

    fresh = _queue_row(c, seeded_app_both["admin_token"], row["id"])

    assert fresh is not None
    assert fresh["external_error"] is None
    assert fresh["external_key"] is None


def test_clearing_takes_the_stamp_off_the_queue_row(state_backend, seeded_app_both):
    """What the operator sees after acting.

    The repository-level release is pinned in ``test_issue_external_unlink_
    pg.py``; this is the same fact from the queue's side, which is the only
    place the web page looks.
    """
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo

    c, admin = seeded_app_both["client"], seeded_app_both["admin_token"]
    row = _file(c, seeded_app_both["analyst_token"])
    issue_reports_repo().mark_external_error(row["id"], error=_ERROR)

    cleared = c.post(
        f"/api/admin/issues/{row['id']}/unlink-external",
        json={"reason": "the intake URL was mistyped and has been fixed"},
        headers=_auth(admin),
    )
    assert cleared.status_code == 200, cleared.text

    assert _queue_row(c, admin, row["id"])["external_error"] is None


def test_the_queue_still_carries_the_key_for_a_linked_report(state_backend, seeded_app_both):
    """The other state the same panel renders. A report the tracker owns is
    not parked — it is somewhere else — and the page distinguishes the two,
    so the envelope has to carry both columns."""
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    issue_reports_repo().mark_external_filed(row["id"], external_key="SUP-7")

    linked = _queue_row(c, seeded_app_both["admin_token"], row["id"])

    assert linked["external_key"] == "SUP-7"
    assert linked["external_error"] is None
