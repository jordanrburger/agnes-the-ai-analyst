from __future__ import annotations

import pytest

from src.corporate_memory.check_scoring import (
    ArmResult,
    cannot_verify,
    futile_verdict,
    proven_verdict,
    run_verdict,
    score_evaluation,
    score_recheck,
)


def _pair(check, base, cand, *, role="proposal", k=3, base_err=0, cand_err=0):
    return [
        ArmResult(check, role, "baseline", base, k, base_err, k),
        ArmResult(check, role, "candidate", cand, k, cand_err, k),
    ]


def test_a_clear_lift_verifies():
    verdict = score_evaluation(_pair("c1", 0, 3), margin=0.5)
    assert (verdict.status, verdict.reason, verdict.baseline_rate, verdict.candidate_rate) == (
        "verified",
        "verified",
        0.0,
        1.0,
    )


def test_a_small_lift_does_not():
    assert score_evaluation(_pair("c1", 1, 2), margin=0.5).reason == "no_lift"


def test_a_lift_exactly_at_the_margin_verifies():
    assert score_evaluation(_pair("c1", 1, 2), margin=1 / 3).status == "verified"


def test_a_baseline_error_never_counts_as_a_baseline_failure():
    results = [
        ArmResult("c1", "proposal", "baseline", 0, 3, 1, 3),
        ArmResult("c1", "proposal", "candidate", 3, 3, 0, 3),
    ]
    verdict = score_evaluation(results, margin=0.5)
    assert (verdict.status, verdict.reason) == ("unverified", "error")


def test_a_regression_in_a_neighbouring_items_check_blocks_verification():
    results = _pair("c1", 0, 3) + _pair("c_other", 3, 2, role="regression")
    assert score_evaluation(results, margin=0.5).reason == "regression"


@pytest.mark.parametrize(
    ("neighbour", "reason"),
    [
        (_pair("c_other", 3, 2, role="regression"), "verified"),
        (_pair("c_other", 2, 1, role="regression"), "verified"),
        (_pair("c_other", 3, 1, role="regression"), "regression"),
        (_pair("c_other", 3, 0, role="regression"), "regression"),
        (
            [
                ArmResult("c_other", "regression", "baseline", 2, 2, 0, 3),
                ArmResult("c_other", "regression", "candidate", 0, 2, 0, 3),
            ],
            "verified",
        ),
    ],
)
def test_with_fair_scoring_a_neighbour_fails_a_proposal_only_by_a_proven_drop_of_the_margin(neighbour, reason):
    assert score_evaluation(_pair("c1", 0, 3) + neighbour, margin=0.5, fair=True).reason == reason


def test_with_fair_scoring_the_proposals_own_checks_still_fail_on_any_drop():
    results = _pair("c1", 0, 3) + _pair("c2", 0, 3) + _pair("c3", 3, 2)
    assert score_evaluation(results, margin=0.5, fair=True).reason == "regression"


def test_a_revised_target_check_that_never_passes_blocks_verification_despite_the_mean_lift():
    results = _pair("c1", 0, 3) + _pair("c2", 0, 3) + _pair("c_revised", 0, 0)
    assert score_evaluation(results, margin=0.5).status == "verified"
    assert score_evaluation(results, margin=0.5, revised={"c_revised"}).reason == "regression"


def test_one_proposal_check_getting_worse_is_a_regression_even_if_the_mean_lifts():
    results = _pair("c1", 0, 3) + _pair("c2", 2, 1)
    assert score_evaluation(results, margin=0.1).reason == "regression"


def test_missing_attempts_are_incomplete_not_failed():
    results = [
        ArmResult("c1", "proposal", "baseline", 0, 1, 0, 3),
        ArmResult("c1", "proposal", "candidate", 3, 3, 0, 3),
    ]
    assert score_evaluation(results, margin=0.5).reason == "incomplete"


def test_a_check_missing_an_arm_is_incomplete():
    results = [ArmResult("c1", "proposal", "candidate", 3, 3, 0, 3)]
    assert score_evaluation(results, margin=0.5).reason == "incomplete"


def test_no_checks_is_unverified():
    verdict = score_evaluation([], margin=0.5)
    assert (verdict.status, verdict.reason) == ("unverified", "no_checks")


def test_only_regression_checks_is_no_checks():
    assert score_evaluation(_pair("c1", 1, 1, role="regression"), margin=0.5).reason == "no_checks"


def test_an_errored_regression_check_blocks_verification():
    results = _pair("c1", 0, 3) + _pair("c_other", 3, 3, role="regression", base_err=1)
    assert score_evaluation(results, margin=0.5).reason == "error"


@pytest.mark.parametrize(
    ("passes", "attempts", "errors", "verdict"),
    [(3, 3, 0, "pass"), (0, 3, 0, "fail"), (1, 3, 0, "flaky"), (2, 3, 1, "error")],
)
def test_run_verdicts_use_the_shared_vocabulary(passes, attempts, errors, verdict):
    assert run_verdict(passes, attempts, errors) == verdict


def _recheck(check_id, passes, attempts, errors=0, expected=3):
    return ArmResult(check_id, "recheck", "baseline", passes, attempts, errors, expected)


def test_all_rechecks_passing_is_passing():
    assert score_recheck([_recheck("c1", 3, 3), _recheck("c2", 3, 3)]).status == "passing"


def test_a_recheck_with_no_passes_is_failing_and_named():
    verdict = score_recheck([_recheck("c1", 3, 3), _recheck("c2", 0, 3)])
    assert (verdict.status, verdict.failing_check_ids) == ("failing", ("c2",))


def test_a_recheck_with_some_passes_is_flaky_not_failing():
    assert score_recheck([_recheck("c1", 1, 3)]).status == "flaky"


def test_an_errored_or_incomplete_recheck_is_unverified_whatever_else_passed():
    assert score_recheck([_recheck("c1", 0, 2, errors=1)]).status == "unverified"
    assert score_recheck([_recheck("c1", 0, 2)]).reason == "incomplete"
    assert score_recheck([]).reason == "no_checks"


def _open(check, arm, passes, attempts, k=3, role="proposal"):
    return ArmResult(check, role, arm, passes, attempts, 0, k)


@pytest.mark.parametrize(
    ("results", "futile"),
    [
        ([_open("c1", "candidate", 0, 0), _open("c1", "baseline", 0, 0)], False),
        ([_open("c1", "candidate", 0, 2), _open("c1", "baseline", 0, 0)], True),
        ([_open("c1", "candidate", 0, 1), _open("c1", "baseline", 0, 0)], False),
        ([_open("c1", "candidate", 3, 3), _open("c1", "baseline", 3, 3)], True),
        ([_open("c1", "candidate", 3, 3), _open("c1", "baseline", 1, 1)], False),
        ([_open("c1", "candidate", 0, 3), _open("c1", "baseline", 0, 3), *_pair("r1", 3, 3, role="regression")], True),
        ([_open("c1", "candidate", 0, 3), _open("c2", "candidate", 0, 0), _open("c1", "baseline", 0, 0), _open("c2", "baseline", 0, 0)], False),
    ],
)
def test_an_evaluation_stops_only_when_even_the_best_remaining_outcome_misses_the_margin(results, futile):
    assert cannot_verify(results, margin=0.5) is futile


@pytest.mark.parametrize(
    ("results", "reason", "rates"),
    [
        ([_open("c1", "candidate", 0, 2), _open("c1", "baseline", 0, 2)], "no_lift", (0.0, 0.0)),
        ([_open("c1", "candidate", 0, 2), _open("c1", "baseline", 3, 3)], "regression", (1.0, 0.0)),
        ([_open("c1", "candidate", 0, 2), _open("c1", "baseline", 0, 1)], "no_lift", (None, 0.0)),
        ([_open("c1", "candidate", 0, 0), _open("c1", "baseline", 3, 3)], "no_lift", (1.0, None)),
        ([_open("c1", "candidate", 1, 2), _open("c1", "baseline", 2, 2)], "no_lift", (1.0, 0.5)),
    ],
)
def test_a_futile_verdict_matches_the_full_scoring_when_every_arm_is_complete_and_hides_partial_rates(
    results, reason, rates
):
    verdict = futile_verdict(results, margin=0.5)
    assert (verdict.status, verdict.reason, verdict.baseline_rate, verdict.candidate_rate) == (
        "unverified",
        reason,
        *rates,
    )


def test_a_futile_verdict_of_a_revised_check_with_no_lift_is_a_regression_like_the_full_scoring():
    results = _pair("c1", 0, 0)
    assert futile_verdict(results, margin=0.5).reason == "no_lift"
    assert futile_verdict(results, margin=0.5, revised={"c1"}).reason == "regression"
    assert score_evaluation(results, margin=0.5, revised={"c1"}).reason == "regression"


@pytest.mark.parametrize(
    ("results", "reason", "rates"),
    [
        ([_open("c1", "candidate", 1, 1), _open("c1", "baseline", 3, 3)], "no_lift", (1.0, None)),
        ([_open("c1", "candidate", 0, 1), _open("c1", "baseline", 3, 3)], "regression", (1.0, None)),
        ([_open("c1", "candidate", 2, 2), _open("c1", "baseline", 2, 2)], "no_lift", (None, None)),
    ],
)
def test_an_early_stop_settles_only_what_every_remaining_attempt_would_leave_standing(results, reason, rates):
    verdict = proven_verdict(results, futile_verdict(results, margin=0.5), margin=0.5)
    assert (verdict.reason, verdict.baseline_rate, verdict.candidate_rate) == (reason, *rates)
