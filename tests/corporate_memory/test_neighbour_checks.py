from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.corporate_memory.neighbour_checks import passed_cleanly, recheck_settled

START = datetime(2026, 11, 10, tzinfo=UTC)


def _run(role, arm, verdict, days_before):
    return {"role": role, "arm": arm, "verdict": verdict, "created_at": START - timedelta(days=days_before)}


@pytest.mark.parametrize(
    ("runs", "clean"),
    [
        ([_run("proposal", "candidate", "pass", 3)], True),
        ([_run("recheck", "baseline", "pass", 1), _run("proposal", "candidate", "flaky", 5)], True),
        ([_run("recheck", "baseline", "flaky", 1), _run("proposal", "candidate", "pass", 5)], False),
        ([_run("proposal", "baseline", "pass", 1), _run("proposal", "candidate", "fail", 5)], False),
        ([_run("proposal", "candidate", "pass", -1)], False),
        ([_run("proposal", "candidate", None, 1), _run("proposal", "candidate", "pass", 2)], True),
        ([], False),
    ],
)
def test_a_neighbour_check_counts_only_after_a_clean_pass_with_its_own_item(runs, clean):
    assert passed_cleanly(runs, before=START) is clean


@pytest.mark.parametrize(
    ("runs", "settled"),
    [
        ([], None),
        ([_run("recheck", "baseline", "pass", 1)], None),
        ([_run("recheck", "baseline", "pass", -1)], True),
        ([_run("recheck", "baseline", "flaky", -1), _run("recheck", "baseline", "pass", -2)], True),
        ([_run("recheck", "baseline", "pass", -1), _run("recheck", "baseline", "fail", -2)], False),
        ([_run("recheck", "baseline", None, -1)], None),
    ],
)
def test_a_held_proposal_waits_until_the_neighbours_recheck_after_it_settles(runs, settled):
    assert recheck_settled(runs, after=START) is settled
