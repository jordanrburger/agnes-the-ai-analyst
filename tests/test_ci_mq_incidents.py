from __future__ import annotations

from scripts.ci.mq_incidents import Attempt, build_incidents

JOB = ("test-shard", "1")


def attempt(
    run_id: str,
    head: str,
    base: str,
    failing: tuple[str, ...] = (),
    number: int = 1,
    event: str = "merge_group",
    pr: str = "",
    at: str = "",
) -> Attempt:
    return Attempt(
        run_id,
        number,
        event,
        head,
        base,
        pr or run_id,
        at or f"2026-10-20T00:00:{int(run_id):02d}Z",
        jobs={JOB},
        failing={test: JOB for test in failing},
    )


def index(*attempts: Attempt) -> dict[tuple[str, int], Attempt]:
    return {(item.run_id, item.number): item for item in attempts}


def test_a_failure_the_entry_ahead_already_had_is_a_cascade_of_that_entry() -> None:
    incidents = build_incidents(
        index(
            attempt("1", "a", "main", ("tests/test_x.py::test_one",)),
            attempt("2", "b", "a", ("tests/test_x.py::test_one", "tests/test_y.py::test_two")),
            attempt("3", "c", "b", ("tests/test_x.py::test_one", "tests/test_y.py::test_two")),
            attempt("4", "d", "main"),
        ),
        {},
    )

    by_run = {item["culprit_run_id"]: item for item in incidents}
    assert set(by_run) == {"1", "2"}
    assert by_run["1"]["failing_tests"] == ["tests/test_x.py::test_one"]
    assert by_run["1"]["cascade_run_ids"] == ["2", "3"]
    assert by_run["2"]["failing_tests"] == ["tests/test_y.py::test_two"]
    assert by_run["2"]["cascade_run_ids"] == ["3"]


def test_a_rebuilt_entry_that_no_longer_sits_on_the_culprit_starts_its_own_incident() -> None:
    incidents = build_incidents(
        index(
            attempt("1", "a", "main", ("tests/test_x.py::test_one",)),
            attempt("2", "b", "main", ("tests/test_x.py::test_one",)),
        ),
        {},
    )

    assert [item["culprit_run_id"] for item in incidents] == ["1", "2"]


def test_a_failure_that_goes_green_elsewhere_is_flaky_and_one_that_does_not_is_real() -> None:
    incidents = build_incidents(
        index(
            attempt("1", "a", "main", ("tests/test_x.py::test_rerun",)),
            attempt("1", "a", "main", (), number=2),
            attempt("2", "b", "a", ("tests/test_y.py::test_same_sha",)),
            attempt("3", "b", "main", (), event="push", pr="2"),
            attempt("4", "c", "b", ("tests/test_z.py::test_real",)),
        ),
        {},
    )

    by_run = {item["culprit_run_id"]: item for item in incidents}
    assert by_run["1"]["flaky_reasons"] == {"tests/test_x.py::test_rerun": ["rerun_green"]}
    assert by_run["2"]["flaky_reasons"] == {"tests/test_y.py::test_same_sha": ["passed_elsewhere"]}
    assert by_run["4"]["flaky"] is False


def test_the_same_test_failing_for_three_unrelated_culprits_is_flaky_unless_a_change_touched_it() -> None:
    test = "tests/test_guard.py::test_every_route"
    runs = [attempt(str(n), f"h{n}", "main", (test,), pr=f"10{n}") for n in range(1, 4)]
    elsewhere = {str(n): {"app/main.py"} for n in range(1, 4)}
    unrelated = build_incidents(index(*runs), elsewhere)
    related = build_incidents(index(*runs), {**elsewhere, "1": {"tests/test_guard.py"}})
    unknown = build_incidents(index(*runs), {})

    assert all(item["flaky_reasons"] == {test: ["multi_culprit"]} for item in unrelated)
    assert all(item["flaky_reasons"] == {} for item in related)
    assert all(item["flaky_reasons"] == {} for item in unknown)


def test_a_requeued_pr_failing_the_same_test_again_and_a_suite_wide_break_are_not_new_defects() -> None:
    test = "tests/test_x.py::test_one"
    wide = tuple(f"tests/test_{n}.py::test_it" for n in range(60))
    incidents = build_incidents(
        index(
            attempt("1", "a", "main", (test,), pr="7"),
            attempt("2", "b", "main", (test,), pr="7"),
            attempt("3", "c", "main", wide, pr="8"),
        ),
        {},
    )

    by_run = {item["culprit_run_id"]: item for item in incidents}
    assert by_run["1"]["requeue_of"] == ""
    assert by_run["2"]["requeue_of"] == "1"
    assert by_run["3"]["mass"] is True
