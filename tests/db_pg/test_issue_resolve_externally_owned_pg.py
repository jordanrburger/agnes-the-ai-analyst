"""Resolving a report the external tracker owns is refused — ``409``.

Once a report has been mirrored to a configured external tracker, that
tracker is the system of record for its status: an agent closes the item
there and the change is pushed back. Resolving the same report locally
produces a state nothing sends onward, and the next push — triggered by any
later activity on the item — carries the tracker's own status with a newer
timestamp, passes the fence, and flips the report back. The admin's
resolution disappears and their resolution note is left sitting on a report
that reads as open.

So the local Resolve is refused exactly when it would be overwritten, and
only then. A report on an instance with no tracker configured, or one filed
before the cutover, has no ``external_key`` and still resolves locally — an
instance that never mirrors anything must keep a way to close its queue.
"""

from __future__ import annotations

import pytest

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
    """Mark the report as filed to the tracker, as a real mirror would."""
    from src.repositories import issue_reports_repo

    issue_reports_repo().mark_external_filed(issue_id, external_key=key)


def test_a_mirrored_report_cannot_be_resolved_locally(state_backend, seeded_app_both):
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _mirror(row["id"])

    r = c.post(
        f"/api/admin/issues/{row['id']}/resolve",
        json={"resolution_note": "fixed"},
        headers=_auth(seeded_app_both["admin_token"]),
    )

    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["error"] == "externally_managed"
    assert "EXT-123" in detail["message"], "the admin needs to know WHERE to close it"

    unchanged = c.get(f"/api/issues/{row['id']}", headers=_auth(seeded_app_both["admin_token"])).json()
    assert unchanged["status"] == "open" and unchanged["resolution_note"] is None


def test_an_unmirrored_report_still_resolves(state_backend, seeded_app_both):
    """The case that must not regress.

    Most instances configure no tracker at all. Refusing there would leave
    them able to file reports and never close one.
    """
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])

    r = c.post(
        f"/api/admin/issues/{row['id']}/resolve",
        json={"resolution_note": "fixed"},
        headers=_auth(seeded_app_both["admin_token"]),
    )

    assert r.status_code == 200 and r.json()["status"] == "resolved"


def test_a_report_whose_filing_failed_still_resolves(state_backend, seeded_app_both):
    """``external_key IS NULL`` is the retry queue, not an owned report.

    A report whose send has not landed yet exists nowhere else, so nothing
    would overwrite a local resolution and refusing would strand it.
    """
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])

    r = c.post(f"/api/admin/issues/{row['id']}/resolve", json={}, headers=_auth(seeded_app_both["admin_token"]))
    assert r.status_code == 200


def test_the_refusal_is_not_an_existence_oracle(state_backend, seeded_app_both):
    """An unknown id is still 404, ahead of the ownership check."""
    _pg_only(state_backend)
    r = seeded_app_both["client"].post(
        "/api/admin/issues/iss_nope/resolve", json={}, headers=_auth(seeded_app_both["admin_token"])
    )
    assert r.status_code == 404 and r.json()["detail"]["error"] == "issue_not_found"


def test_the_ownership_check_lives_in_the_guarded_update(state_backend, seeded_app_both):
    """Devin review on #2611 — the check must not be a separate read.

    The handler used to read ``external_key`` and then call ``resolve()`` in
    its own transaction, so an outbound filing committing between the two
    let a local resolve land on a report the tracker had just taken over.
    Driving the repository directly is what proves the guard moved: if it
    were still only in the API layer, this call would resolve the report.
    """
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo
    from src.repositories.issue_reports_pg import IssueExternallyManaged

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _mirror(row["id"])

    with pytest.raises(IssueExternallyManaged) as caught:
        issue_reports_repo().resolve(row["id"], resolved_by="admin@example.com", resolution_note="fixed")

    assert caught.value.external_key == "EXT-123"
    assert issue_reports_repo().get(row["id"])["status"] == "open"


def test_an_already_resolved_unmirrored_report_still_says_already_resolved(state_backend, seeded_app_both):
    """The two 409s stay distinguishable.

    Folding ownership into the same guard means one zero-row update now has
    three causes; this pins that the pre-existing one still reports itself
    correctly rather than being swallowed by the new branch.
    """
    _pg_only(state_backend)
    from src.repositories import issue_reports_repo
    from src.repositories.issue_reports_pg import IssueAlreadyResolved

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    repo = issue_reports_repo()
    repo.resolve(row["id"], resolved_by="admin@example.com", resolution_note="fixed")

    with pytest.raises(IssueAlreadyResolved):
        repo.resolve(row["id"], resolved_by="other@example.com", resolution_note="again")


def test_a_non_admin_is_still_refused_before_anything_else(state_backend, seeded_app_both):
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _mirror(row["id"])

    r = c.post(f"/api/admin/issues/{row['id']}/resolve", json={}, headers=_auth(seeded_app_both["analyst_token"]))
    assert r.status_code == 403
