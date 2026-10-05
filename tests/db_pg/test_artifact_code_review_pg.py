"""Per-version security review state for viewer-mode live data — repository
contract, on Postgres (migration ``0157``, Postgres-only under the A3 ratchet).

The state lives on ``artifact_versions`` (``code_review_*`` columns). What the
repository has to guarantee:

- a request is idempotent unless forced: an existing verdict survives a
  second "make sure it is reviewed" call;
- a result write is FENCED by the run token it was requested with, so a slow
  job cannot overwrite a newer request or an admin's override;
- an admin override clears the run token, which fences any job in flight.
"""

from __future__ import annotations

import pytest

from tests.db_pg.test_artifacts_pg import _mk, _reserve, repo  # noqa: F401  (fixture re-exported)


@pytest.fixture
def live_version(repo):  # noqa: F811
    pub = _mk(repo)
    n = _reserve(repo, pub["id"], state="live")
    return pub["id"], n


def test_a_fresh_version_has_no_review(repo, live_version):  # noqa: F811
    pid, n = live_version
    row = repo.get_version(pid, n)
    assert row["code_review_state"] is None
    assert row["code_review_run"] is None


def test_request_sets_pending_once_unless_forced(repo, live_version):  # noqa: F811
    pid, n = live_version
    assert repo.request_code_review(pid, n, run="r1") is True
    row = repo.get_version(pid, n)
    assert row["code_review_state"] == "pending"
    assert row["code_review_run"] == "r1"
    assert row["code_review_requested_at"] is not None

    # Not forced: an existing state is left alone.
    assert repo.request_code_review(pid, n, run="r2") is False
    assert repo.get_version(pid, n)["code_review_run"] == "r1"

    # Forced (a re-run): a new run replaces the old one and clears the verdict.
    repo.set_code_review_result(pid, n, run="r1", state="flagged", findings=[{"why": "x"}], reviewer="m", note=None)
    assert repo.request_code_review(pid, n, run="r3", force=True) is True
    row = repo.get_version(pid, n)
    assert row["code_review_state"] == "pending"
    assert row["code_review_run"] == "r3"
    assert row["code_review_findings"] == []
    assert row["code_review_reviewed_at"] is None


def test_result_write_is_fenced_by_the_run(repo, live_version):  # noqa: F811
    pid, n = live_version
    repo.request_code_review(pid, n, run="r1")
    repo.request_code_review(pid, n, run="r2", force=True)
    # The superseded job's answer is dropped.
    assert (
        repo.set_code_review_result(pid, n, run="r1", state="approved", findings=[], reviewer="m", note=None) is False
    )
    assert repo.get_version(pid, n)["code_review_state"] == "pending"
    findings = [{"severity": "high", "where": "inline script #1", "why": "sends rows away", "source": "llm"}]
    assert repo.set_code_review_result(
        pid, n, run="r2", state="flagged", findings=findings, reviewer="m1", note="n", binding="b1", policy="p1"
    )
    row = repo.get_version(pid, n)
    assert row["code_review_state"] == "flagged"
    assert row["code_review_binding"] == "b1" and row["code_review_policy"] == "p1"
    assert row["code_review_findings"] == findings
    assert row["code_review_reviewer"] == "m1"
    assert row["code_review_note"] == "n"
    assert row["code_review_reviewed_at"] is not None


def test_override_fences_a_job_in_flight(repo, live_version):  # noqa: F811
    pid, n = live_version
    repo.request_code_review(pid, n, run="r1")
    assert repo.override_code_review(pid, n, reviewer="admin:u2", note="checked by hand") is not None
    row = repo.get_version(pid, n)
    assert row["code_review_state"] == "approved"
    assert row["code_review_reviewer"] == "admin:u2"
    assert row["code_review_note"] == "checked by hand"
    assert row["code_review_run"] is None
    # The job that was running when the admin decided cannot undo it.
    assert repo.set_code_review_result(pid, n, run="r1", state="flagged", findings=[], reviewer="m", note=None) is False
    assert repo.get_version(pid, n)["code_review_state"] == "approved"


def test_revoke_holds_the_version_for_an_admin(repo, live_version):  # noqa: F811
    pid, n = live_version
    repo.override_code_review(pid, n, reviewer="admin:u2", note="ok", binding="b1")
    before = repo.override_code_review(pid, n, reviewer="admin:u2", note="changed my mind", state="needs_admin")
    assert before == {"code_review_state": "approved"}
    row = repo.get_version(pid, n)
    assert row["code_review_state"] == "needs_admin"
    assert row["code_review_binding"] is None
    # A forced re-request clears the binding too.
    repo.request_code_review(pid, n, run="r9", force=True)
    assert repo.get_version(pid, n)["code_review_binding"] is None


def test_override_of_a_missing_version_returns_none(repo):  # noqa: F811
    pub = _mk(repo)
    assert repo.override_code_review(pub["id"], 42, reviewer="admin:u2", note="x") is None


def test_state_is_constrained(repo, live_version):  # noqa: F811
    import sqlalchemy as sa

    pid, n = live_version
    with pytest.raises(sa.exc.IntegrityError), repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET code_review_state = 'maybe' WHERE artifact_id = :p AND number = :n"),
            {"p": pid, "n": n},
        )


def test_rerun_claims_are_budgeted_per_window(repo, live_version):  # noqa: F811
    """Migration ``0158``: an Editor's re-runs of one version, atomically
    counted in a rolling window; a window that has passed starts over."""
    import sqlalchemy as sa

    pid, n = live_version
    for _ in range(3):
        assert repo.claim_code_review_rerun(pid, n, limit=3, window_seconds=3600) is True
    assert repo.claim_code_review_rerun(pid, n, limit=3, window_seconds=3600) is False
    row = repo.get_version(pid, n)
    assert row["code_review_reruns"] == 3 and row["code_review_rerun_window_at"] is not None
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET code_review_rerun_window_at = now() - interval '2 hours' "
                "WHERE artifact_id = :pid AND number = :n"
            ),
            {"pid": pid, "n": n},
        )
    assert repo.claim_code_review_rerun(pid, n, limit=3, window_seconds=3600) is True
    assert repo.get_version(pid, n)["code_review_reruns"] == 1


def test_rerun_claim_of_a_missing_version_is_refused(repo):  # noqa: F811
    assert repo.claim_code_review_rerun("nope", 1, limit=3, window_seconds=3600) is False
