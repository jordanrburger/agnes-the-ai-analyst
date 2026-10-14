import pytest

from scripts.ci.queue_reentry_guard import Removal, comment_body, decide, failing_tests

EJECTED = Removal("2026-10-14T18:20:13Z", "failed_checks", "63aba619e")


@pytest.mark.parametrize(
    ("removal", "head_at_ejection", "head_now", "labelled", "action"),
    [
        pytest.param(EJECTED, "b1cbcbf90", "b1cbcbf90", False, "dequeue", id="same-commit-after-failed-checks"),
        pytest.param(EJECTED, "b1cbcbf90", "b1cbcbf90", True, "allow-once", id="queue-retry-label-vouches"),
        pytest.param(EJECTED, "b1cbcbf90", "b3f54e40d", False, "allow", id="new-commit-since-ejection"),
        pytest.param(Removal("t", "manual", "x"), "b1cbcbf90", "b1cbcbf90", False, "allow", id="manual-removal"),
        pytest.param(Removal("t", "merge_conflict", "x"), "a", "a", False, "allow", id="merge-conflict"),
        pytest.param(None, None, "b1cbcbf90", False, "allow", id="never-ejected"),
        pytest.param(EJECTED, None, "b1cbcbf90", False, "allow", id="ejected-head-unknown"),
    ],
)
def test_only_an_unchanged_reentry_after_failed_checks_is_taken_out(
    removal, head_at_ejection, head_now, labelled, action
):
    assert decide(removal, head_at_ejection, head_now, labelled).action == action


def test_the_comment_names_the_failures_the_run_and_both_ways_back():
    body = comment_body(
        EJECTED,
        "b1cbcbf90abc",
        [f"test-shard (10): tests/test_x.py::test_{i} failed" for i in range(7)],
        "https://github.com/o/r/actions/runs/1",
    )

    assert "`b1cbcbf90`" in body
    assert "tests/test_x.py::test_4 failed" in body
    assert "tests/test_x.py::test_5 failed" not in body
    assert "https://github.com/o/r/actions/runs/1" in body
    assert "push a fix" in body
    assert "`queue-retry`" in body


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
