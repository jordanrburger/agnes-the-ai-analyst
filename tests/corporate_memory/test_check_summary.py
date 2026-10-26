from __future__ import annotations

from src.corporate_memory.check_summary import tally_evaluation


def _run(check, arm, passes, *, role="proposal", attempts=3, verdict="closed"):
    return {"check_id": check, "arm": arm, "role": role, "passes": passes, "attempts": attempts, "verdict": verdict}


def test_a_tally_counts_the_proposals_own_answers_and_names_every_check_that_got_worse():
    tally = tally_evaluation(
        [
            _run("own", "baseline", 1),
            _run("own", "candidate", 3),
            _run("kept", "baseline", 3),
            _run("kept", "candidate", 2),
            _run("neighbour", "baseline", 3, role="regression"),
            _run("neighbour", "candidate", 1, role="regression"),
            _run("open", "baseline", 0, verdict=None),
        ]
    )
    assert tally.without_item is not None and tally.with_item is not None
    assert (tally.without_item.passes, tally.without_item.attempts) == (4, 6)
    assert (tally.with_item.passes, tally.with_item.attempts) == (5, 6)
    assert [(c.check_id, c.role) for c in tally.worse] == [("kept", "proposal"), ("neighbour", "regression")]


def test_a_tally_gives_no_counts_when_the_checks_ran_a_different_number_of_times():
    tally = tally_evaluation(
        [_run("a", "baseline", 1), _run("a", "candidate", 3), _run("b", "baseline", 2, attempts=2)]
    )
    assert (tally.with_item, tally.without_item) == (None, None)
