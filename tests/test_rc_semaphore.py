from __future__ import annotations

import base64
import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sem = _load("rc_semaphore_under_test", "scripts/rc/semaphore.py")


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


FAKE_JWT = f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64({'sub': 'u-1', 'typ': 'pat'})}.c2lnbmF0dXJlLW5vdC1yZWFs"


def _junit(cases: list[str]) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<testsuites><testsuite name="pytest">\n'
        + "\n".join(cases)
        + "\n</testsuite></testsuites>\n"
    )


def _case(module: str, name: str, body: str = "") -> str:
    return f'<testcase classname="tests.remote.{module}" name="{name}">{body}</testcase>'


FAIL = '<failure message="assert 200 == 500">trace</failure>'
SKIP = '<skipped type="pytest.skip" message="not here">skip</skipped>'
XFAIL_MESSAGE = "known: TEAG-1 | AssertionError: assert 200 == 500"
XFAIL = f'<skipped type="pytest.xfail" message="{XFAIL_MESSAGE}"/>'

RC_JUNIT = _junit(
    [
        _case("test_smoke", "test_version"),
        _case("test_smoke", "test_health", f'<failure message="503 for Authorization: Bearer {FAKE_JWT}">t</failure>'),
        _case("test_auth_guards", "test_known", XFAIL),
        _case("test_auth_guards", "test_known_regressed", XFAIL),
        _case("test_query_guards", "test_both", FAIL),
        _case("test_cli", "test_new", FAIL),
        _case("test_chat_turns", "test_changed", FAIL),
        _case("test_route_sweep", "test_skipped_there", FAIL),
        _case("test_boundaries", "test_fixed"),
        _case("ui.test_pages", "test_page[home]", FAIL),
    ]
)
BASELINE_JUNIT = _junit(
    [
        _case("test_smoke", "test_version"),
        _case("test_smoke", "test_health"),
        _case("test_auth_guards", "test_known", XFAIL),
        _case("test_auth_guards", "test_known_regressed"),
        _case("test_query_guards", "test_both", FAIL),
        _case("test_chat_turns", "test_changed"),
        _case("test_route_sweep", "test_skipped_there", SKIP),
        _case("ui.test_pages", "test_page[home]"),
    ]
)
KNOWN_YAML = """\
test_auth_guards.py::test_known:
  issue: TEAG-1
  note: one
  match: 'assert 200 == 500'
test_auth_guards.py::test_known_regressed:
  issue: TEAG-1
  note: one
test_boundaries.py::test_fixed:
  finding: F-2
"""
CANDIDATE = sem.Candidate(
    tag="v2026.42.0",
    digest="sha256:" + "c" * 64,
    commit="0123456789abcdef0123456789abcdef01234567",
    run_url="https://github.com/o/r/actions/runs/9",
    commit_url="https://github.com/o/r/commit/0123456789abcdef0123456789abcdef01234567",
)
COLOURS = {sem.GREEN: "#2EB67D", sem.AMBER: "#ECB22E", sem.RED: "#E01E5A"}
COLOUR_ARGS = ["--slack-green", "#2EB67D", "--slack-amber", "#ECB22E", "--slack-red", "#E01E5A"]
FINISHED = {
    "config": "success",
    "version_check": "success",
    "install": "success",
    "pytest_exit": "1",
    "scan": "clean",
}


def _tests_dir(
    tmp_path: Path, *, junit: str | None = RC_JUNIT, outcome: dict | None = FINISHED, known: bool = True
) -> Path:
    directory = tmp_path / "tests"
    directory.mkdir()
    if junit is not None:
        (directory / "junit.xml").write_text(junit)
    if outcome is not None:
        (directory / "outcome.json").write_text(json.dumps(outcome))
    if known:
        (directory / "known_issues.yaml").write_text(KNOWN_YAML)
    return directory


def _baseline_dir(tmp_path: Path, *, junit: str | None = BASELINE_JUNIT, changed: list[str] = ()) -> tuple[Path, Path]:
    directory = tmp_path / "baseline"
    directory.mkdir()
    if junit is not None:
        (directory / "junit.xml").write_text(junit)
    (directory / "version.json").write_text(json.dumps({"build_tag": "stable-2026.09.40"}))
    (directory / "test-commit.txt").write_text("fedcba9876543210fedcba9876543210fedcba98\n")
    changed_file = tmp_path / "changed.txt"
    changed_file.write_text("\n".join(changed) + "\n")
    return directory, changed_file


def _verdict(
    tmp_path, *, tests_result="success", baseline=True, changed=("tests/remote/test_chat_turns.py",), **kwargs
):
    tests = _tests_dir(tmp_path, **kwargs)
    base = None
    if baseline:
        directory, changed_file = _baseline_dir(tmp_path, changed=list(changed))
        base = sem.load_baseline(directory, "https://github.com/o/r/actions/runs/7", changed_file)
    return sem.evaluate(CANDIDATE, tests_result=tests_result, tests_dir=tests, baseline=base), base


def test_classes_follow_the_baseline_and_the_test_files(tmp_path):
    verdict, _ = _verdict(tmp_path)
    by_class = {(f.node_id, f.cls, f.reason) for f in verdict.failures}
    assert by_class == {
        ("test_smoke.py::test_health", sem.CLASS_REGRESSION, ""),
        ("ui/test_pages.py::test_page[home]", sem.CLASS_REGRESSION, ""),
        ("test_auth_guards.py::test_known_regressed", sem.CLASS_REGRESSION, sem.REASON_KNOWN_PASSES_ON_BASELINE),
        ("test_query_guards.py::test_both", sem.CLASS_IN_PRODUCTION, ""),
        ("test_cli.py::test_new", sem.CLASS_NOT_COMPARED, sem.REASON_ABSENT),
        ("test_chat_turns.py::test_changed", sem.CLASS_NOT_COMPARED, sem.REASON_CHANGED),
        ("test_route_sweep.py::test_skipped_there", sem.CLASS_NOT_COMPARED, sem.REASON_SKIPPED),
    }
    assert verdict.colour == sem.RED
    assert verdict.known_failing == [("test_auth_guards.py::test_known", XFAIL_MESSAGE, "baseline fails too")]
    assert verdict.known_passing == [("test_boundaries.py::test_fixed", "F-2")]
    assert (verdict.passed, verdict.total) == (2, 10)
    assert verdict.unfinished == []


@pytest.mark.parametrize(
    "shared",
    ["tests/remote/conftest.py", "tests/remote/_config.py", "tests/remote/ui/conftest.py", "tests/remote/corpus/a.csv"],
)
def test_changed_shared_test_code_compares_nothing(tmp_path, shared):
    verdict, base = _verdict(tmp_path, changed=["tests/remote/test_chat_turns.py", shared])
    by_reason = {f.node_id: f.reason for f in verdict.failures}
    assert by_reason["test_chat_turns.py::test_changed"] == sem.REASON_CHANGED
    assert {by_reason[node] for node in by_reason if node != "test_chat_turns.py::test_changed"} == {sem.REASON_SHARED}
    assert {f.cls for f in verdict.failures} == {sem.CLASS_NOT_COMPARED}
    assert verdict.colour == sem.AMBER
    text = sem.render_summary(verdict, CANDIDATE, base, None, max_items=5, max_message_chars=80)
    assert f"Shared test code differs too (1 files, first `{shared}`)" in text


@pytest.mark.parametrize(
    "path", ["tests/remote/test_smoke.py", "tests/remote/ui/test_pages.py", "tests/remote/known_issues.yaml"]
)
def test_test_modules_and_the_known_issues_are_not_shared_code(tmp_path, path):
    assert sem.is_shared_test_code(path) is False


def test_without_a_baseline_nothing_is_red(tmp_path):
    verdict, _ = _verdict(tmp_path, baseline=False)
    assert {f.cls for f in verdict.failures} == {sem.CLASS_NOT_COMPARED}
    assert {f.reason for f in verdict.failures} == {sem.REASON_NO_BASELINE}
    assert verdict.colour == sem.AMBER


PASSING_JUNIT = _junit([_case("test_smoke", "test_version"), _case("test_smoke", "test_health")])


def test_a_passing_suite_without_a_baseline_is_amber_and_keeps_last_green(tmp_path):
    previous = {"tag": "v2026.41.0"}
    verdict, _ = _verdict(tmp_path, baseline=False, junit=PASSING_JUNIT)
    assert verdict.failures == []
    assert verdict.unfinished == []
    assert verdict.colour == sem.AMBER
    assert sem.next_last_green(verdict.colour, CANDIDATE, previous) is previous
    summary = sem.render_summary(verdict, CANDIDATE, None, previous, max_items=5, max_message_chars=80)
    assert summary.startswith("## RC acceptance v2026.42.0: AMBER\n")
    assert sem.NO_BASELINE_VERDICT in summary
    slack_blob = json.dumps(sem.render_slack(verdict, CANDIDATE, None, max_items=5, colours=COLOURS))
    assert sem.NO_BASELINE_VERDICT in slack_blob


def test_a_passing_suite_with_a_baseline_without_junit_is_amber(tmp_path):
    tests = _tests_dir(tmp_path, junit=PASSING_JUNIT)
    directory, changed = _baseline_dir(tmp_path, junit=None)
    base = sem.load_baseline(directory, "https://x/7", changed)
    verdict = sem.evaluate(CANDIDATE, tests_result="success", tests_dir=tests, baseline=base)
    assert verdict.failures == []
    assert verdict.colour == sem.AMBER
    assert sem.NO_BASELINE_VERDICT in sem.render_summary(
        verdict, CANDIDATE, base, None, max_items=5, max_message_chars=80
    )


def test_a_passing_suite_with_a_baseline_is_green(tmp_path):
    verdict, _ = _verdict(tmp_path, junit=PASSING_JUNIT)
    assert verdict.colour == sem.GREEN


def test_a_regression_stays_red_whatever_the_baseline_says_elsewhere(tmp_path):
    junit = _junit([_case("test_smoke", "test_version", FAIL)])
    verdict, _ = _verdict(tmp_path, junit=junit)
    assert verdict.colour == sem.RED


def test_only_known_failures_is_green(tmp_path):
    junit = _junit([_case("test_smoke", "test_version"), _case("test_auth_guards", "test_known", XFAIL)])
    verdict, _ = _verdict(tmp_path, junit=junit)
    assert verdict.colour == sem.GREEN
    assert verdict.failures == []


def test_a_known_test_failing_outside_its_match_is_a_regression(tmp_path):
    junit = _junit([_case("test_smoke", "test_version"), _case("test_auth_guards", "test_known", FAIL)])
    verdict, _ = _verdict(tmp_path, junit=junit)
    assert [(f.node_id, f.cls) for f in verdict.failures] == [("test_auth_guards.py::test_known", sem.CLASS_REGRESSION)]
    assert verdict.known_failing == []
    assert verdict.colour == sem.RED
    (tmp_path / "retuned").mkdir()
    retuned, _ = _verdict(tmp_path / "retuned", junit=junit, changed=["tests/remote/known_issues.yaml"])
    assert [f.cls for f in retuned.failures] == [sem.CLASS_IN_PRODUCTION]


def test_a_known_issue_now_passing_is_amber(tmp_path):
    junit = _junit([_case("test_smoke", "test_version"), _case("test_boundaries", "test_fixed")])
    verdict, base = _verdict(tmp_path, junit=junit)
    assert verdict.failures == []
    assert verdict.known_passing == [("test_boundaries.py::test_fixed", "F-2")]
    assert verdict.colour == sem.AMBER
    summary = sem.render_summary(verdict, CANDIDATE, base, None, max_items=5, max_message_chars=80)
    assert "test_boundaries.py::test_fixed" in summary
    slack_blob = json.dumps(sem.render_slack(verdict, CANDIDATE, base, max_items=5, colours=COLOURS))
    assert "test_boundaries.py::test_fixed" in slack_blob


@pytest.mark.parametrize(
    ("tests_result", "outcome", "junit", "expected"),
    [
        ("failure", None, None, "ended 'failure' before it recorded"),
        ("failure", {**FINISHED, "config": "failure"}, None, "configuration did not pass (failure)"),
        ("failure", {**FINISHED, "version_check": "failure"}, None, "rc-qa runs the candidate did not pass"),
        ("failure", {**FINISHED, "install": "skipped"}, None, "installing the suite did not pass (skipped)"),
        ("success", {**FINISHED, "pytest_exit": ""}, None, "did not finish"),
        ("success", {**FINISHED, "pytest_exit": "2"}, None, "exit code 2 (interrupted)"),
        ("failure", {**FINISHED, "scan": "leaked"}, None, "matched the secret scanner"),
        ("failure", {**FINISHED, "scan": "missing"}, None, "wrote no junit report"),
        ("cancelled", FINISHED, RC_JUNIT, "the job ended 'cancelled'"),
    ],
)
def test_unfinished_steps_are_named_and_red(tmp_path, tests_result, outcome, junit, expected):
    verdict, _ = _verdict(tmp_path, tests_result=tests_result, outcome=outcome, junit=junit)
    assert len(verdict.unfinished) == 1
    assert expected in verdict.unfinished[0]
    assert verdict.colour == sem.RED


def test_an_unreadable_junit_is_unfinished(tmp_path):
    verdict, _ = _verdict(tmp_path, junit="<html>")
    assert verdict.colour == sem.RED
    assert "unreadable" in verdict.unfinished[0]


def test_a_missing_known_issues_file_is_a_note(tmp_path):
    junit = _junit([_case("test_auth_guards", "test_known_regressed", FAIL)])
    verdict, _ = _verdict(tmp_path, junit=junit, known=False)
    assert verdict.colour == sem.RED, "without the list, a failure that passes on the baseline is a regression"
    assert "every failure counts as new" in verdict.notes[0]


def test_an_invalid_known_issues_file_is_unfinished(tmp_path):
    tests = _tests_dir(tmp_path, junit=PASSING_JUNIT)
    (tests / "known_issues.yaml").write_text("test_smoke.py::test_version:\n  issue: 123\n")
    verdict = sem.evaluate(CANDIDATE, tests_result="success", tests_dir=tests, baseline=None)
    assert verdict.colour == sem.RED
    assert "known_issues.yaml" in verdict.unfinished[0]


def test_last_green_moves_only_on_green():
    previous = {"tag": "v2026.41.0"}
    assert sem.next_last_green(sem.AMBER, CANDIDATE, previous) is previous
    assert sem.next_last_green(sem.RED, CANDIDATE, None) is None
    green = sem.next_last_green(sem.GREEN, CANDIDATE, previous)
    assert green == {
        "tag": "v2026.42.0",
        "digest": CANDIDATE.digest,
        "commit": CANDIDATE.commit,
        "run_url": CANDIDATE.run_url,
    }


def test_summary_redacts_and_caps(tmp_path):
    verdict, base = _verdict(tmp_path)
    text = sem.render_summary(verdict, CANDIDATE, base, None, max_items=1, max_message_chars=200)
    assert text.startswith("## RC acceptance v2026.42.0: RED\n")
    assert FAKE_JWT not in text
    assert "**Product regression (RED): 3**" in text
    assert "- … and 2 more (see the junit artifact)" in text
    assert "1 test files differ" in text
    assert "Last green: none recorded yet." in text


def test_slack_payload_is_escaped_redacted_and_names_the_run(tmp_path):
    verdict, base = _verdict(tmp_path, outcome={**FINISHED, "pytest_exit": "2"})
    payload = sem.render_slack(verdict, CANDIDATE, base, max_items=10, colours=COLOURS)
    blob = json.dumps(payload)
    assert payload["text"] == "🔴 RC acceptance v2026.42.0: RED"
    assert "<https://github.com/o/r/actions/runs/9|RC acceptance run>" in blob
    assert "exit code 2" in blob
    assert FAKE_JWT not in blob


def test_cli_writes_every_output(tmp_path, monkeypatch):
    tests = _tests_dir(tmp_path, junit=_junit([_case("test_smoke", "test_version")]))
    directory, changed = _baseline_dir(tmp_path)
    previous = tmp_path / "previous.json"
    previous.write_text(json.dumps({"tag": "v2026.41.0", "digest": "sha256:" + "d" * 64}))
    output = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    out = {name: tmp_path / f"{name}.out" for name in ("summary", "slack", "result", "last_green")}
    code = sem.main(
        [
            "--candidate-tag", CANDIDATE.tag, "--candidate-digest", CANDIDATE.digest,
            "--candidate-commit", CANDIDATE.commit, "--run-url", CANDIDATE.run_url, "--tests-result", "success",
            "--commit-url", CANDIDATE.commit_url, *COLOUR_ARGS,
            "--tests-dir", str(tests), "--baseline-dir", str(directory), "--baseline-run-url", "https://x/7",
            "--changed-files", str(changed), "--previous-last-green", str(previous),
            "--max-items", "5", "--max-message-chars", "100",
            "--summary-out", str(out["summary"]), "--slack-out", str(out["slack"]),
            "--result-out", str(out["result"]), "--last-green-out", str(out["last_green"]),
        ]
    )  # fmt: skip
    assert code == 0
    assert output.read_text().splitlines() == ["colour=GREEN", "telemetry_status=info"]
    result = json.loads(out["result"].read_text())
    assert result["colour"] == "GREEN"
    assert result["counts"]["total"] == 1
    assert json.loads(out["last_green"].read_text())["tag"] == CANDIDATE.tag
    slack_payload = json.loads(out["slack"].read_text())
    assert slack_payload["text"] == "🟢 RC acceptance v2026.42.0: GREEN"
    assert slack_payload["attachments"][0]["color"] == COLOURS[sem.GREEN]
    assert "Last green: `v2026.42.0`" in out["summary"].read_text()
