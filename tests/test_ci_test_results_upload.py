from __future__ import annotations

import gzip

from scripts.ci import test_results_upload as upload

JUNIT = """<testsuites><testsuite name="pytest" timestamp="2026-10-16T01:02:03">
<testcase classname="tests.api.test_x.TestThing" name="test_ok[a.b]" time="0.5"/>
<testcase classname="connectors.jira.tests.test_y" name="test_flaky" time="1.0"/>
<testcase classname="tests.test_z" name="test_bad" time="0.1"><failure message="x"/></testcase>
<testcase classname="tests.test_z" name="test_err" time="0.1"><error message="x"/></testcase>
<testcase classname="tests.test_z" name="test_skip" time="0"><skipped/></testcase>
</testsuite></testsuites>"""


def test_junit_rows_carry_node_id_outcome_and_rerun_flag(tmp_path):
    shard = tmp_path / "ci-results-test-shard-3"
    shard.mkdir()
    (shard / "junit.xml").write_text(JUNIT)
    (shard / "reruns.txt").write_text("connectors/jira/tests/test_y.py::test_flaky\n")

    rows = upload.parse_junit(shard, "now")

    by_id = {row["test_id"]: row for row in rows}
    assert by_id["tests/api/test_x.py::TestThing::test_ok[a.b]"]["outcome"] == "passed"
    assert by_id["connectors/jira/tests/test_y.py::test_flaky"]["passed_on_rerun"] == "true"
    assert by_id["tests/test_z.py::test_bad"]["outcome"] == "failed"
    assert by_id["tests/test_z.py::test_err"]["outcome"] == "error"
    assert by_id["tests/test_z.py::test_skip"]["outcome"] == "skipped"
    assert {row["job"] for row in rows} == {"test-shard"}
    assert {row["shard"] for row in rows} == {"3"}


def test_run_context_reads_the_pr_number_from_the_queue_ref_and_drops_a_null_base():
    context = upload.run_context(
        {
            "EVENT_NAME": "merge_group",
            "HEAD_REF": "refs/heads/gh-readonly-queue/main/pr-4321-abcdef",
            "BASE_SHA": "0" * 40,
        }
    )

    assert context["pr_number"] == "4321"
    assert context["base_sha"] == ""


def test_csv_has_no_header_and_follows_the_column_order():
    payload = upload.to_csv_gz(["a", "b"], [{"a": "1", "b": "x,y"}])

    assert gzip.decompress(payload).decode() == '1,"x,y"\n'


def test_upload_skips_cleanly_without_its_configuration(tmp_path, monkeypatch):
    for name in ("KEBOOLA_STORAGE_TOKEN", "KEBOOLA_API_URL", "KEBOOLA_BUCKET"):
        monkeypatch.delenv(name, raising=False)

    assert upload.main([str(tmp_path)]) == 0


def test_only_failures_and_rerun_recoveries_become_result_rows_and_every_shard_gets_a_run_row(tmp_path):
    shard = tmp_path / "ci-results-test-pg-1"
    shard.mkdir()
    (shard / "junit.xml").write_text(JUNIT)
    (shard / "reruns.txt").write_text("connectors/jira/tests/test_y.py::test_flaky\n")
    broken = tmp_path / "ci-results-test-pg-2"
    broken.mkdir()
    (broken / "junit.xml").write_text("<testsuites><testsuite")
    plus = tmp_path / "ci-results-cq-plus-shard-4"
    plus.mkdir()
    (plus / "junit.xml").write_text(JUNIT)

    results, _, runs = upload.build_tables(tmp_path, {"event": "merge_group"}, [], "now")

    assert {row["test_id"] for row in results if row["job"] == "test-pg"} == {
        "connectors/jira/tests/test_y.py::test_flaky",
        "tests/test_z.py::test_bad",
        "tests/test_z.py::test_err",
    }
    by_job = {row["job"]: row for row in runs}
    assert set(by_job) == {"test-pg", "cq-plus-shard"}
    assert by_job["test-pg"]["tests_run"] == "5"
    assert by_job["test-pg"]["tests_failed"] == "2"
    assert by_job["test-pg"]["tests_passed_on_rerun"] == "1"
    files = upload.build_file_rows(tmp_path, {"run_id": "9", "run_attempt": "1"}, "now")
    assert {(row["job"], row["test_file"]) for row in files} == {
        (job, path)
        for job in ("test-pg", "cq-plus-shard")
        for path in ("connectors/jira/tests/test_y.py", "tests/test_z.py", "tests/api/test_x.py")
    }


def test_collected_lists_hold_every_node_id_of_a_shard(tmp_path):
    shard = tmp_path / "in" / "ci-results-test-shard-3"
    shard.mkdir(parents=True)
    (shard / "junit.xml").write_text(JUNIT)

    assert upload.write_collected(tmp_path / "in", tmp_path / "out", "now") == 1

    listing = gzip.decompress((tmp_path / "out" / "collected-tests-test-shard-3.txt.gz").read_bytes()).decode()
    assert len(listing.splitlines()) == 5
    assert "tests/api/test_x.py::TestThing::test_ok[a.b]" in listing.splitlines()
