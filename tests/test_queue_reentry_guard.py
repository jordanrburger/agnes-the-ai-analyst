import pytest

from scripts.ci.queue_reentry_guard import (
    MAX_FAILURES_LISTED,
    RETRY_LABEL,
    Removal,
    comment_body,
    decide,
    failing_tests,
    latest_removal,
    rerun_plan,
    retest_status,
)

EJECTED = Removal("2026-10-14T18:20:13Z", "failed_checks", "63aba619e")


@pytest.mark.parametrize(
    ("removal", "retest", "labelled", "action"),
    [
        pytest.param(EJECTED, "success", False, "allow", id="retest-green-on-this-head"),
        pytest.param(EJECTED, "absent", False, "dequeue", id="no-retest-yet"),
        pytest.param(EJECTED, "pending", False, "dequeue", id="retest-still-running"),
        pytest.param(EJECTED, "failure", False, "dequeue", id="retest-failed"),
        pytest.param(EJECTED, "failure", True, "allow-once", id="queue-retry-label-vouches"),
        pytest.param(Removal("t", "manual", "x"), "absent", False, "allow", id="manual-removal"),
        pytest.param(Removal("t", "merge_conflict", "x"), "absent", False, "allow", id="merge-conflict"),
        pytest.param(None, "absent", False, "allow", id="never-ejected"),
    ],
)
def test_a_pr_ejected_on_failed_checks_reenters_only_after_its_retest_passed(removal, retest, labelled, action):
    assert decide(removal, retest, labelled).action == action


@pytest.mark.parametrize(
    ("runs", "status"),
    [
        pytest.param([], "absent", id="no-check"),
        pytest.param([{"status": "in_progress", "started_at": "2"}], "pending", id="running"),
        pytest.param(
            [
                {"status": "completed", "conclusion": "failure", "started_at": "1"},
                {"status": "completed", "conclusion": "success", "started_at": "2"},
            ],
            "success",
            id="latest-run-wins",
        ),
        pytest.param(
            [{"status": "completed", "conclusion": "cancelled", "started_at": "1"}], "failure", id="cancelled"
        ),
        pytest.param(
            [{"status": "completed", "conclusion": "skipped", "started_at": "2"}], "absent", id="skipped-not-ejected"
        ),
        pytest.param(
            [{"status": "completed", "conclusion": "success", "started_at": "0"}], "absent", id="passed-before-ejection"
        ),
        pytest.param(
            [
                {"status": "completed", "conclusion": "failure", "started_at": "2"},
                {"status": "queued", "started_at": None},
            ],
            "pending",
            id="queued-not-started",
        ),
    ],
)
def test_the_latest_retest_check_since_the_ejection_decides_its_status(runs, status):
    assert retest_status(runs, "1") == status


@pytest.mark.parametrize(
    ("run", "step"),
    [
        pytest.param(None, "none", id="no-ci-run"),
        pytest.param({"status": "completed", "created_at": "0"}, "rerun", id="finished"),
        pytest.param({"status": "in_progress", "created_at": "2"}, "running", id="started-after-ejection"),
        pytest.param({"status": "in_progress", "created_at": "0"}, "cancel", id="started-before-ejection"),
    ],
)
def test_a_ci_run_from_before_the_ejection_is_replaced_and_a_later_one_is_left_running(run, step):
    assert rerun_plan(run, "1") == step


def test_the_comment_carries_the_head_the_failures_the_run_and_the_label():
    failures = [f"tests/test_x.py::test_{i}: failed" for i in range(MAX_FAILURES_LISTED + 2)]

    body = comment_body(
        EJECTED,
        "b1cbcbf90abc",
        "absent",
        failures,
        "https://github.com/o/r/actions/runs/1",
        "https://github.com/o/r/actions/runs/2",
    )

    assert "b1cbcbf90" in body
    assert all(failure in body for failure in failures[:MAX_FAILURES_LISTED])
    assert failures[MAX_FAILURES_LISTED] not in body
    assert "https://github.com/o/r/actions/runs/1" in body
    assert RETRY_LABEL in body


def test_only_annotations_that_name_a_test_are_listed():
    messages = [
        "Process completed with exit code 1.",
        "test-shard result was 'cancelled', expected 'success'",
        '"The ubuntu-latest label will migrate to Ubuntu 26"',
        "tests/test_agent_builder_scope_contract.py::test_listing_reads_scope_once: AssertionError: x\nmore",
        "connectors/jira/tests/test_x.py::TestY::test_z[a]: failed on setup",
    ]

    assert failing_tests(messages) == [
        "tests/test_agent_builder_scope_contract.py::test_listing_reads_scope_once: AssertionError: x",
        "connectors/jira/tests/test_x.py::TestY::test_z[a]: failed on setup",
    ]


def test_the_guards_own_dequeue_does_not_hide_the_ejection_before_it():
    nodes = [
        {"createdAt": "2026-10-14T20:32:53Z", "reason": "failed_checks", "beforeCommit": {"oid": "8b8e9d2e1"}},
        {"createdAt": "2026-10-15T08:06:43Z", "reason": "manual", "beforeCommit": None},
    ]

    removal = latest_removal(nodes)

    assert removal == Removal("2026-10-14T20:32:53Z", "failed_checks", "8b8e9d2e1")
    assert decide(removal, "absent", False).action == "dequeue"
