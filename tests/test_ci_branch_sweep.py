"""Decision rules of scripts/ci/branch_sweep.py — which branches count as abandoned."""

from __future__ import annotations

import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from scripts.ci.branch_sweep import (
    CLOSED_GRACE_DAYS,
    Branch,
    PullRequest,
    _parse_branch,
    classify,
    delete_branch,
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


def test_commits_pushed_after_pr_closed_keep_branch_however_old():
    # Those commits live only on the branch; deleting it could lose them.
    branch = _branch(committed_days=400, prs=[_pr(5, "CLOSED", 300, head="b" * 40)])
    assert not _decide(branch).delete


def test_branch_without_pr_is_kept_however_old():
    decision = _decide(_branch(committed_days=400))
    assert not decision.delete
    assert "no PR" in decision.reason


def _pr_node(number: int, state: str, closed: str | None = "2026-09-01T00:00:00Z") -> dict:
    return {"number": number, "state": state, "closedAt": closed, "headRefOid": HEAD}


def test_open_pr_older_than_the_newest_closed_one_still_keeps_the_branch():
    # The open PR comes from its own list, so newer closed PRs cannot push it
    # off a truncated one.
    node = {
        "name": "zs/topic",
        "target": {"oid": HEAD, "committedDate": "2026-08-01T00:00:00Z"},
        "open": {"nodes": [_pr_node(100, "OPEN", None)]},
        "latest": {"nodes": [_pr_node(110, "CLOSED")]},
    }
    branch = _parse_branch(node)
    assert branch is not None
    assert not _decide(branch).delete


pytestmark_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def clone(tmp_path, monkeypatch):
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    _git(tmp_path, "init", "-q", str(work))
    _git(work, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "a")
    _git(work, "remote", "add", "origin", str(remote))
    _git(work, "push", "-q", "origin", "HEAD:refs/heads/topic")
    monkeypatch.chdir(work)
    return work, remote


@pytestmark_git
def test_delete_branch_deletes_when_sha_matches(clone):
    work, remote = clone
    assert delete_branch("topic", _git(work, "rev-parse", "HEAD")) == "deleted"
    assert _git(remote, "branch", "--list", "topic") == ""


@pytestmark_git
def test_delete_branch_keeps_a_branch_that_moved(clone):
    work, remote = clone
    old = _git(work, "rev-parse", "HEAD")
    _git(work, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "b")
    _git(work, "push", "-q", "origin", "HEAD:refs/heads/topic")
    assert delete_branch("topic", old) == "changed"
    assert _git(remote, "rev-parse", "topic") == _git(work, "rev-parse", "HEAD")
