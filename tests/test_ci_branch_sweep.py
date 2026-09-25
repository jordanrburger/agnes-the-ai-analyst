"""Decision rules of scripts/ci/branch_sweep.py — which branches count as abandoned."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from scripts.ci.branch_sweep import (
    CLOSED_GRACE_DAYS,
    NO_PR_MAX_AGE_DAYS,
    Branch,
    PullRequest,
    classify,
)

NOW = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)
HEAD = "a" * 40


def _days_ago(days: int) -> datetime:
    return NOW - timedelta(days=days)


def _branch(name: str = "zs/topic", *, committed_days: int = 1, prs=()) -> Branch:
    return Branch(name, HEAD, _days_ago(committed_days), list(prs))


def _pr(number: int, state: str, closed_days: int | None = None, head: str = HEAD) -> PullRequest:
    closed = _days_ago(closed_days) if closed_days is not None else None
    return PullRequest(number, state, closed, head)


def _decide(branch: Branch):
    return classify(branch, default_branch="main", now=NOW)


def test_default_branch_is_never_deleted():
    assert not _decide(_branch("main", committed_days=999)).delete


def test_open_pr_keeps_branch_however_old():
    branch = _branch(committed_days=400, prs=[_pr(1, "OPEN"), _pr(0, "CLOSED", 300)])
    decision = _decide(branch)
    assert not decision.delete
    assert "#1" in decision.reason


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_finished_pr_past_grace_is_deleted(state):
    branch = _branch(prs=[_pr(5, state, CLOSED_GRACE_DAYS + 1)])
    assert _decide(branch).delete


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_finished_pr_within_grace_is_kept(state):
    branch = _branch(prs=[_pr(5, state, CLOSED_GRACE_DAYS - 1)])
    assert not _decide(branch).delete


def test_newest_pr_decides_not_an_older_one():
    # Old PR closed long ago, a newer one closed yesterday: still in grace.
    branch = _branch(prs=[_pr(1, "CLOSED", 90), _pr(2, "CLOSED", 1)])
    assert not _decide(branch).delete


def test_commits_pushed_after_pr_closed_fall_back_to_commit_age():
    fresh = _branch(committed_days=2, prs=[_pr(5, "CLOSED", 60, head="b" * 40)])
    stale = _branch(committed_days=NO_PR_MAX_AGE_DAYS + 1, prs=[_pr(5, "CLOSED", 60, head="b" * 40)])
    assert not _decide(fresh).delete
    assert _decide(stale).delete


def test_branch_without_pr_is_kept_while_recent():
    assert not _decide(_branch(committed_days=NO_PR_MAX_AGE_DAYS - 1)).delete


def test_branch_without_pr_is_deleted_once_old():
    decision = _decide(_branch(committed_days=NO_PR_MAX_AGE_DAYS + 1))
    assert decision.delete
    assert "no PR" in decision.reason
