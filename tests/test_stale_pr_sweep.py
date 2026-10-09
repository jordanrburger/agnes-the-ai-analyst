from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from scripts.dev import stale_pr_sweep
from scripts.dev.pr_next_step import (
    FALLBACK,
    REQUIRED_CHECKS,
    RULES,
    Check,
    DevinStatus,
    Signals,
    SignalsUnavailable,
    State,
    Thread,
)
from scripts.dev.stale_pr_sweep import OpenPr, Route, parse_open_prs, report, sweep

REPO_ROOT = Path(__file__).resolve().parents[1]
PUSHED = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
NOW = PUSHED + timedelta(days=3)
DAY = timedelta(hours=24)


def _pr(number: int, *, idle: timedelta = 2 * DAY, bot: bool = False, release_cut: bool = False) -> OpenPr:
    return OpenPr(number, f"PR {number}", "dependabot" if bot else "an-author", bot, NOW - idle, release_cut)


def _signals(number: int, **changes: object) -> Signals:
    base = Signals(
        number=number,
        state="OPEN",
        is_draft=False,
        author="an-author",
        head_sha="a" * 40,
        pushed_at=PUSHED,
        mergeable="MERGEABLE",
        review_decision="APPROVED",
        auto_merge_since=None,
        queued_since=None,
        last_removal=None,
        checks=tuple(Check(name, "SUCCESS", PUSHED, PUSHED + timedelta(minutes=20)) for name in REQUIRED_CHECKS),
        devin_status=DevinStatus("SUCCESS", "Completed analysis", PUSHED + timedelta(minutes=3)),
        threads=(),
        bridge_last_success_at=NOW - timedelta(minutes=5),
    )
    return dataclasses.replace(base, **changes)


def _run(prs: list[OpenPr], signals: dict[int, Signals | Exception]) -> dict[int, stale_pr_sweep.Row]:
    def collect(n: int) -> Signals:
        value = signals[n]
        if isinstance(value, Exception):
            raise value
        return value

    return {row.pr: row for row in sweep(prs, collect, now=NOW, stale_after=DAY, workers=1)}


def test_only_prs_idle_longer_than_the_limit_are_classified():
    rows = _run([_pr(1), _pr(2, idle=timedelta(hours=3))], {1: _signals(1)})
    assert set(rows) == {1}


def test_an_open_release_cut_comes_first_even_when_it_is_fresh():
    prs = [_pr(1, idle=5 * DAY), _pr(2, idle=timedelta(hours=1), release_cut=True)]
    rows = sweep(prs, lambda n: _signals(n), now=NOW, stale_after=DAY, workers=1)
    assert [row.pr for row in rows] == [2, 1]
    assert report(rows).startswith("## Release cut open")


def test_the_author_gets_the_classifier_step():
    rows = _run([_pr(1)], {1: _signals(1)})
    assert (rows[1].route, rows[1].state) == (Route.AUTHOR, State.AUTO_MERGE_OFF)
    assert "gh pr merge 1 --merge --auto" in rows[1].comment()


def test_a_draft_goes_to_its_author_in_words_for_a_person():
    rows = _run([_pr(1)], {1: _signals(1, is_draft=True)})
    assert (rows[1].route, rows[1].state) == (Route.AUTHOR, State.DRAFT)
    comment = rows[1].comment()
    assert "gh pr ready 1" in comment and "say why in the PR body" in comment
    assert "--ship" not in comment


def test_a_draft_stacked_on_another_pr_is_left_alone():
    rows = _run([_pr(1)], {1: _signals(1, is_draft=True, parent_pr=2, base_ref="parent-branch")})
    assert rows[1].route == Route.MOVING


@pytest.mark.parametrize(
    "changes",
    [
        {"auto_merge_since": NOW - DAY, "queued_since": NOW - DAY},
        {"checks": (Check("test", "IN_PROGRESS", PUSHED, None),)},
        {"devin_status": DevinStatus("ERROR", "failed", PUSHED + timedelta(minutes=3))},
    ],
)
def test_a_pr_stuck_past_its_deadline_goes_to_a_person_not_the_author(changes):
    rows = _run([_pr(1)], {1: _signals(1, **changes)})
    assert rows[1].route == Route.HUMAN


def test_the_stalled_bridge_header_comes_from_one_bridge_check():
    rows = _run([_pr(1)], {1: _signals(1)})
    assert "bridge is not running" in report(list(rows.values()), stalled=True)
    assert "bridge is not running" not in report(list(rows.values()))
    assert stale_pr_sweep.bridge_stalled(None, NOW)
    assert not stale_pr_sweep.bridge_stalled(NOW - timedelta(minutes=5), NOW)


@pytest.mark.parametrize(
    ("changes", "state"),
    [
        ({"review_decision": "REVIEW_REQUIRED", "author_association": "COLLABORATOR"}, State.APPROVAL_NEEDS_HUMAN),
        ({"review_decision": "REVIEW_REQUIRED", "bridge_last_success_at": NOW - DAY}, State.BRIDGE_STALLED),
    ],
)
def test_what_the_author_cannot_clear_goes_to_a_person(changes, state):
    rows = _run([_pr(1)], {1: _signals(1, **changes)})
    assert (rows[1].route, rows[1].state) == (Route.HUMAN, state)


def test_a_bot_pr_is_never_commented_on_even_when_red():
    red = tuple(Check(name, "FAILURE", PUSHED, PUSHED) for name in REQUIRED_CHECKS)
    rows = _run([_pr(1, bot=True)], {1: _signals(1, checks=red, author_type="Bot")})
    assert (rows[1].route, rows[1].state) == (Route.HUMAN, State.CI_FAILED)


def test_a_wait_that_is_not_overdue_is_left_alone():
    queued = _signals(1, auto_merge_since=NOW - timedelta(minutes=10), queued_since=NOW - timedelta(minutes=5))
    rows = _run([_pr(1)], {1: queued})
    assert (rows[1].route, rows[1].state) == (Route.MOVING, State.IN_QUEUE)


def test_unreadable_signals_are_unknown_not_guessed():
    rows = _run([_pr(1)], {1: SignalsUnavailable("no push of aaaaaaaaa in the branch activity")})
    assert rows[1].route == Route.UNKNOWN
    assert "unknown" in report(list(rows.values()))


def test_a_transient_read_failure_is_retried_once():
    calls = []

    def flaky(n: int) -> Signals:
        calls.append(n)
        if len(calls) == 1:
            raise SignalsUnavailable("i/o timeout")
        return _signals(n)

    [row] = sweep([_pr(1)], flaky, now=NOW, stale_after=DAY, workers=1)
    assert (row.route, len(calls)) == (Route.AUTHOR, 2)


def test_open_devin_findings_go_to_the_author():
    thread = Thread(resolved=False, resolver=None, opened_by="devin-ai-integration", last_by="devin-ai-integration")
    rows = _run([_pr(1)], {1: _signals(1, threads=(thread,), review_decision="REVIEW_REQUIRED")})
    assert (rows[1].route, rows[1].state) == (Route.AUTHOR, State.DEVIN_FINDINGS_OPEN)


def test_the_comment_marker_names_state_and_head_so_a_repeat_is_skipped():
    rows = _run([_pr(1)], {1: _signals(1)})
    assert rows[1].marker == f"<!-- stale-pr-sweep:auto-merge-off:{'a' * 40} -->"
    assert rows[1].comment().rstrip().endswith(rows[1].marker)


def test_post_skips_a_pr_that_already_carries_the_same_marker(monkeypatch):
    row = _run([_pr(1)], {1: _signals(1)})[1]
    posted = []
    monkeypatch.setattr(stale_pr_sweep, "_gh", lambda *args: row.comment())
    monkeypatch.setattr(stale_pr_sweep.subprocess, "run", lambda *args, **kwargs: posted.append(args))
    assert stale_pr_sweep.post("o/r", row) is False
    assert not posted


def test_a_list_as_long_as_the_limit_is_refused():
    item = {"number": 1, "title": "t", "author": {"login": "a"}, "updatedAt": "2026-10-01T00:00:00Z", "labels": []}
    with pytest.raises(SystemExit):
        parse_open_prs([item, item], limit=2)


def test_parse_reads_bots_and_the_release_cut_label():
    raw = [
        {
            "number": 7,
            "title": "release: v1",
            "author": {"login": "app/github-actions", "is_bot": True},
            "updatedAt": "2026-10-01T00:00:00Z",
            "labels": [{"name": "release-cut"}],
        }
    ]
    [pr] = parse_open_prs(raw)
    assert pr.author_is_bot and pr.release_cut


def test_the_json_output_carries_every_row(monkeypatch, capsys):
    monkeypatch.setattr(stale_pr_sweep, "list_open_prs", lambda repo: [_pr(1)])
    monkeypatch.setattr(stale_pr_sweep.pr_next_step, "collect", lambda repo, n: _signals(n))
    monkeypatch.setattr(stale_pr_sweep.pr_next_step, "bridge_last_success", lambda repo: None)
    stale_pr_sweep.main(["--repo", "o/r", "--json"])
    out = json.loads(capsys.readouterr().out)
    [row] = out["rows"]
    assert out["bridge_stalled"] is True
    assert (row["pr"], row["route"], row["posted"]) == (1, "author", None)


def test_the_skill_runs_the_script():
    skill = (REPO_ROOT / ".claude/skills/stale-pr-sweep/SKILL.md").read_text()
    assert "scripts/dev/stale_pr_sweep.py" in skill


def test_the_skill_names_every_state_the_author_cannot_clear():
    skill = (REPO_ROOT / ".claude/skills/stale-pr-sweep/SKILL.md").read_text()
    person_row = next(line for line in skill.splitlines() if line.startswith("| person |"))
    for rule in (*RULES, FALLBACK):
        assert (f"`{rule.state.value}`" in person_row) == (not rule.author_can_clear), rule.state


def test_an_unreadable_bridge_is_reported_and_the_sweep_goes_on(monkeypatch, capsys):
    def broken(repo):
        raise SignalsUnavailable("gh run list failed")

    monkeypatch.setattr(stale_pr_sweep, "list_open_prs", lambda repo: [_pr(1)])
    monkeypatch.setattr(stale_pr_sweep.pr_next_step, "collect", lambda repo, n: _signals(n))
    monkeypatch.setattr(stale_pr_sweep.pr_next_step, "bridge_last_success", broken)
    assert stale_pr_sweep.main(["--repo", "o/r"]) == 0
    assert "could not be read" in capsys.readouterr().out
