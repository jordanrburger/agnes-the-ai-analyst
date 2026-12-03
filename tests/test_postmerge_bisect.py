import json

import pytest

from scripts.ci.postmerge_bisect import (
    bisect_first_bad,
    failing_twice,
    group_by_culprit,
    is_quarantined,
    jobs_passed,
    lane_install,
    lane_jobs,
    without_redundant_rollup,
    parse_summary_failures,
    quarantine_owner,
    read_quarantine,
    recorded_pass,
    run_covers_full_suite,
    should_report_bisect,
    split_flaky,
    jobs_conclusion,
    jobs_settled,
    transition,
    write_state,
)

HISTORY = [f"c{i}" for i in range(8)]
GOOD = "good"


def history_with_breaks(breaks: dict[str, str]):
    def run_at(sha: str, tests: list[str]) -> set[str]:
        if sha == GOOD:
            return set()
        index = HISTORY.index(sha)
        return {t for t in tests if t in breaks and index >= HISTORY.index(breaks[t])}

    return run_at


def culprit_of(outcome, test):
    return HISTORY[outcome.culprit_index[test]]


def test_a_single_culprit_is_found_in_log_steps():
    probe = history_with_breaks({"tests/a.py::t": "c5"})
    outcome = bisect_first_bad(HISTORY, GOOD, ["tests/a.py::t"], probe)
    assert culprit_of(outcome, "tests/a.py::t") == "c5"
    assert len(outcome.steps) <= 1 + 3


def test_the_first_commit_after_the_good_one_can_be_the_culprit():
    probe = history_with_breaks({"tests/a.py::t": "c0"})
    outcome = bisect_first_bad(HISTORY, GOOD, ["tests/a.py::t"], probe)
    assert culprit_of(outcome, "tests/a.py::t") == "c0"


def test_a_test_failing_on_the_good_commit_has_no_culprit_in_range():
    def probe(sha: str, tests: list[str]) -> set[str]:
        return set(tests)

    outcome = bisect_first_bad(HISTORY, GOOD, ["tests/a.py::t"], probe)
    assert outcome.fails_at_good == ["tests/a.py::t"]
    assert outcome.culprit_index == {}


def test_two_tests_with_different_culprits_are_grouped_per_commit():
    probe = history_with_breaks({"tests/a.py::one": "c2", "tests/b.py::two": "c6", "tests/b.py::three": "c6"})
    tests = ["tests/a.py::one", "tests/b.py::two", "tests/b.py::three"]
    outcome = bisect_first_bad(HISTORY, GOOD, tests, probe)
    assert group_by_culprit(outcome, HISTORY) == {
        "c2": ["tests/a.py::one"],
        "c6": ["tests/b.py::two", "tests/b.py::three"],
    }


def test_a_test_that_passes_on_the_second_try_is_flaky_and_never_confirmed():
    def run_at(sha: str, tests: list[str]) -> set[str]:
        return {"tests/real.py::t"} & set(tests)

    confirmed, flaky = split_flaky(run_at, "head", ["tests/flaky.py::t", "tests/real.py::t"])
    assert confirmed == ["tests/real.py::t"]
    assert flaky == ["tests/flaky.py::t"]


def test_a_flake_during_the_bisect_does_not_move_the_culprit():
    seen: set[tuple[str, str]] = set()
    breaks = history_with_breaks({"tests/a.py::t": "c4"})

    def run_at(sha: str, tests: list[str]) -> set[str]:
        failed = breaks(sha, tests)
        if sha == "c1" and ("c1", "once") not in seen:
            seen.add(("c1", "once"))
            failed = set(tests)
        return failed

    outcome = bisect_first_bad(HISTORY, GOOD, ["tests/a.py::t"], failing_twice(run_at))
    assert culprit_of(outcome, "tests/a.py::t") == "c4"


def test_the_pytest_short_summary_yields_node_ids_and_collection_errors():
    log = """2026-10-16T01:00:00.1234567Z ============ short test summary info ============
2026-10-16T01:00:00.1234567Z FAILED tests/test_a.py::test_one[x y] - assert 1 == 2
2026-10-16T01:00:00.1234567Z ERROR tests/test_b.py - ImportError: nope
2026-10-16T01:00:00.1234567Z FAILED tests/test_a.py::test_one[x y] - again
2026-10-16T01:00:00.1234567Z ======= 2 failed in 5.00s =======
FAILED tests/test_c.py::outside
"""
    assert parse_summary_failures(log) == ["tests/test_a.py::test_one[x y]", "tests/test_b.py"]


def test_quarantine_matches_node_id_prefix_or_file_and_skips_expired_entries(tmp_path):
    path = tmp_path / "quarantine.json"
    path.write_text(
        json.dumps(
            {
                "default_owner": "someone",
                "entries": [
                    {"test": "tests/test_a.py::test_one", "expires": "2026-12-01"},
                    {"test": "tests/test_b.py", "expires": "2026-12-01"},
                    {"test": "tests/test_c.py::Klass", "expires": "2026-12-01"},
                    {"test": "tests/test_old.py", "expires": "2026-01-01"},
                ],
            }
        )
    )
    quarantine = read_quarantine(path, "2026-10-16")
    assert is_quarantined("tests/test_a.py::test_one", quarantine)
    assert is_quarantined("tests/test_b.py::anything", quarantine)
    assert is_quarantined("tests/test_c.py::Klass::test_x", quarantine)
    assert is_quarantined("tests/test_a.py::test_one[x]", quarantine)
    assert not is_quarantined("tests/test_a.py::test_one_more", quarantine)
    assert not is_quarantined("tests/test_a.py::test_two", quarantine)
    assert not is_quarantined("tests/test_old.py::test_x", quarantine)
    assert quarantine_owner(path) == "someone"
    assert read_quarantine(tmp_path / "absent.json", "2026-10-16") == []


def test_only_a_run_with_every_shard_green_counts_as_the_full_suite():
    sizes = {"test-shard": 2, "test-pg": 1}
    jobs = [
        {"name": "test-shard (1)", "conclusion": "success"},
        {"name": "test-shard (2)", "conclusion": "success"},
        {"name": "test-pg (1)", "conclusion": "success"},
    ]
    assert run_covers_full_suite(jobs, sizes)
    assert not run_covers_full_suite(jobs[:2], sizes)
    assert not run_covers_full_suite([*jobs[:2], {"name": "test-pg (1)", "conclusion": "skipped"}], sizes)


def test_a_sibling_with_a_longer_id_is_not_evidence_that_a_skipped_test_passed():
    output = "tests/test_a.py::test_one SKIPPED (no browser)\ntests/test_a.py::test_one_more PASSED [ 50%]\n"
    assert not recorded_pass(output, "tests/test_a.py::test_one")
    assert recorded_pass(output, "tests/test_a.py::test_one_more")


@pytest.mark.parametrize(
    ("previous", "current", "expected"),
    [
        ("green", "red", "turned_red"),
        ("unknown", "red", "turned_red"),
        ("red", "red", None),
        ("red", "green", "recovered"),
        ("green", "green", None),
        ("unknown", "green", None),
    ],
)
def test_slack_is_told_only_when_the_state_of_main_changes(previous, current, expected):
    assert transition(previous, current) == expected


def test_a_still_red_main_reports_the_bisect_again_only_for_a_new_culprit():
    assert not should_report_bisect({"reported": ["abc12345"]}, ["abc12345"])
    assert should_report_bisect({"reported": ["abc12345"]}, ["def67890"])
    assert should_report_bisect({"reported": []}, ["none"])


def test_the_state_is_written_into_a_directory_that_does_not_exist_yet(tmp_path):
    target = tmp_path / "state" / "state.json"
    write_state(str(target), "green", "abc", "1", [])
    assert json.loads(target.read_text(encoding="utf-8")) == {
        "state": "green",
        "head": "abc",
        "run": "1",
        "reported": [],
    }


def test_a_failed_nightly_only_job_is_triaged_alone_in_its_own_environment():
    shard = {"name": "test-shard (1)", "conclusion": "failure"}
    rich = {"name": "rich-extras", "conclusion": "failure"}
    assert lane_jobs([shard, rich]) == [rich]
    assert lane_jobs([shard]) == [shard]
    assert lane_install(["test-shard (1)", "rich-extras", "docker-e2e"]) == ["dev", "server", "docling", "embeddings"]
    assert lane_install(["test-shard (1)"]) == ["dev", "server", "extraction"]
    assert not jobs_settled([{"name": "rich-extras", "status": "in_progress"}])
    assert jobs_settled([{**rich, "status": "completed"}]) and jobs_conclusion([rich]) == "failure"
    rollup = {"name": "test", "conclusion": "failure"}
    assert without_redundant_rollup([rollup, shard]) == [shard]
    assert without_redundant_rollup([rollup]) == [rollup]
    jobs = [{"name": "rich-extras", "conclusion": "success"}, {"name": "test-pg (1)", "conclusion": "failure"}]
    assert jobs_passed(jobs, ["rich-extras"])
    assert not jobs_passed(jobs, ["rich-extras", "test-pg (1)"])
    assert jobs_passed(jobs, [])
