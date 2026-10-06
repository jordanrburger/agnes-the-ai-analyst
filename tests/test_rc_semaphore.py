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

RC_JUNIT = _junit(
    [
        _case("test_smoke", "test_version"),
        _case("test_smoke", "test_health", f'<failure message="503 for Authorization: Bearer {FAKE_JWT}">t</failure>'),
        _case("test_auth_guards", "test_known", FAIL),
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
        _case("test_auth_guards", "test_known"),
        _case("test_query_guards", "test_both", FAIL),
        _case("test_chat_turns", "test_changed"),
        _case("test_route_sweep", "test_skipped_there", SKIP),
        _case("ui.test_pages", "test_page[home]"),
    ]
)
KNOWN_YAML = """\
test_auth_guards.py::test_known:
  finding: F-1
  issue: '#1'
test_boundaries.py::test_fixed:
  finding: F-2
"""
CANDIDATE = sem.Candidate(
    night="2026-10-02",
    tag="stable-2026.10.3",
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
    "budget_run": "true",
    "budget_reason": "120 minutes",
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
        ("test_query_guards.py::test_both", sem.CLASS_IN_PRODUCTION, ""),
        ("test_cli.py::test_new", sem.CLASS_NOT_COMPARED, sem.REASON_ABSENT),
        ("test_chat_turns.py::test_changed", sem.CLASS_NOT_COMPARED, sem.REASON_CHANGED),
        ("test_route_sweep.py::test_skipped_there", sem.CLASS_NOT_COMPARED, sem.REASON_SKIPPED),
    }
    assert verdict.colour == sem.RED
    assert verdict.known_failing == [("test_auth_guards.py::test_known", "F-1", "baseline passed: regression")]
    assert verdict.known_passing == [("test_boundaries.py::test_fixed", "F-2")]
    assert (verdict.passed, verdict.total) == (2, 9)
    assert verdict.unfinished == []


def test_a_changed_test_file_is_never_red(tmp_path):
    junit = _junit([_case("test_smoke", "test_health", FAIL)])
    verdict, _ = _verdict(tmp_path, junit=junit, changed=["tests/remote/test_smoke.py"])
    assert [f.cls for f in verdict.failures] == [sem.CLASS_NOT_COMPARED]
    assert verdict.colour == sem.AMBER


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


def test_a_baseline_without_junit_compares_nothing(tmp_path):
    tests = _tests_dir(tmp_path)
    directory, changed = _baseline_dir(tmp_path, junit=None)
    base = sem.load_baseline(directory, "https://x/7", changed)
    verdict = sem.evaluate(CANDIDATE, tests_result="success", tests_dir=tests, baseline=base)
    assert {f.reason for f in verdict.failures} == {sem.REASON_NO_BASELINE}
    assert "left no junit report" in sem.render_summary(
        verdict, CANDIDATE, base, None, max_items=5, max_message_chars=80
    )


PASSING_JUNIT = _junit([_case("test_smoke", "test_version"), _case("test_smoke", "test_health")])


def test_a_passing_suite_without_a_baseline_is_amber_and_keeps_last_green(tmp_path):
    previous = {"night": "2026-10-01", "tag": "stable-2026.10.1"}
    verdict, _ = _verdict(tmp_path, baseline=False, junit=PASSING_JUNIT)
    assert verdict.failures == []
    assert verdict.unfinished == []
    assert verdict.colour == sem.AMBER
    assert sem.next_last_green(verdict.colour, CANDIDATE, previous) is previous
    summary = sem.render_summary(verdict, CANDIDATE, None, previous, max_items=5, max_message_chars=80)
    assert summary.startswith("## RC nightly 2026-10-02: AMBER\n")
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
    junit = _junit([_case("test_smoke", "test_version"), _case("test_auth_guards", "test_known", FAIL)])
    verdict, _ = _verdict(tmp_path, junit=junit)
    assert verdict.colour == sem.GREEN
    assert verdict.failures == []


@pytest.mark.parametrize(
    ("tests_result", "outcome", "junit", "expected"),
    [
        ("failure", None, None, "ended 'failure' before it recorded"),
        ("failure", {**FINISHED, "config": "failure"}, None, "configuration did not pass (failure)"),
        ("failure", {**FINISHED, "version_check": "failure"}, None, "rc-qa runs the candidate did not pass"),
        ("failure", {**FINISHED, "install": "skipped"}, None, "installing the suite did not pass (skipped)"),
        (
            "success",
            {**FINISHED, "budget_run": "false", "budget_reason": "only 3 minutes left"},
            None,
            "only 3 minutes left",
        ),
        ("success", {**FINISHED, "pytest_exit": ""}, None, "did not finish"),
        ("success", {**FINISHED, "pytest_exit": "2"}, None, "exit code 2 (interrupted)"),
        ("failure", {**FINISHED, "scan": "leaked"}, None, "matched the secret scanner"),
        ("failure", {**FINISHED, "scan": "missing"}, None, "wrote no junit report"),
        ("cancelled", FINISHED, RC_JUNIT, "the job ended 'cancelled'"),
    ],
)
def test_unfinished_steps_are_named_and_never_green(tmp_path, tests_result, outcome, junit, expected):
    verdict, _ = _verdict(tmp_path, tests_result=tests_result, outcome=outcome, junit=junit)
    assert len(verdict.unfinished) == 1
    assert expected in verdict.unfinished[0]
    assert verdict.colour in (sem.AMBER, sem.RED)


def test_no_results_at_all_is_amber_not_green(tmp_path):
    verdict, _ = _verdict(tmp_path, outcome={**FINISHED, "pytest_exit": ""}, junit=None)
    assert verdict.colour == sem.AMBER
    assert verdict.total == 0


def test_an_unreadable_junit_is_unfinished(tmp_path):
    verdict, _ = _verdict(tmp_path, junit="<html>")
    assert verdict.colour == sem.AMBER
    assert "unreadable" in verdict.unfinished[0]


def test_a_missing_known_issues_file_is_a_note(tmp_path):
    junit = _junit([_case("test_auth_guards", "test_known", FAIL)])
    verdict, _ = _verdict(tmp_path, junit=junit, known=False)
    assert verdict.colour == sem.RED, "without the list, a failure that passes on the baseline is a regression"
    assert "every failure counts as new" in verdict.notes[0]


def test_last_green_moves_only_on_green():
    previous = {"night": "2026-10-01", "tag": "stable-2026.10.1"}
    assert sem.next_last_green(sem.AMBER, CANDIDATE, previous) is previous
    assert sem.next_last_green(sem.RED, CANDIDATE, None) is None
    green = sem.next_last_green(sem.GREEN, CANDIDATE, previous)
    assert green == {
        "night": "2026-10-02",
        "tag": "stable-2026.10.3",
        "digest": CANDIDATE.digest,
        "commit": CANDIDATE.commit,
        "run_url": CANDIDATE.run_url,
    }


def test_summary_redacts_and_caps(tmp_path):
    verdict, base = _verdict(tmp_path)
    text = sem.render_summary(verdict, CANDIDATE, base, None, max_items=1, max_message_chars=200)
    assert text.startswith("## RC nightly 2026-10-02: RED\n")
    assert FAKE_JWT not in text
    assert "**Product regression (RED): 2**" in text
    assert "- … and 1 more (see the junit artifact)" in text
    assert "1 test files differ" in text
    assert "Last green: none recorded yet." in text


def test_slack_payload_is_escaped_redacted_and_names_the_run(tmp_path):
    verdict, base = _verdict(tmp_path, outcome={**FINISHED, "pytest_exit": "2"})
    payload = sem.render_slack(verdict, CANDIDATE, base, max_items=10, colours=COLOURS)
    blob = json.dumps(payload)
    assert payload["text"] == "🔴 RC nightly 2026-10-02: RED"
    assert "<https://github.com/o/r/actions/runs/9|night run>" in blob
    assert "exit code 2" in blob
    assert FAKE_JWT not in blob


def test_cli_writes_every_output(tmp_path, monkeypatch):
    tests = _tests_dir(tmp_path, junit=_junit([_case("test_smoke", "test_version")]))
    directory, changed = _baseline_dir(tmp_path)
    previous = tmp_path / "previous.json"
    previous.write_text(json.dumps({"night": "2026-10-01", "tag": "stable-2026.10.1", "digest": "sha256:" + "d" * 64}))
    output = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    out = {name: tmp_path / f"{name}.out" for name in ("summary", "slack", "result", "last_green")}
    code = sem.main(
        [
            "--night", CANDIDATE.night, "--candidate-tag", CANDIDATE.tag, "--candidate-digest", CANDIDATE.digest,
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
    assert slack_payload["text"] == "🟢 RC nightly 2026-10-02: GREEN"
    assert slack_payload["attachments"][0]["color"] == COLOURS[sem.GREEN]
    assert "Last green: night 2026-10-02" in out["summary"].read_text()


def test_cli_baseline_without_changed_files_is_a_usage_error(tmp_path, capsys):
    tests = _tests_dir(tmp_path)
    code = sem.main(
        [
            "--night", "n", "--candidate-tag", "t", "--candidate-digest", "d", "--candidate-commit", "c",
            "--run-url", "u", "--commit-url", "c", *COLOUR_ARGS, "--tests-result", "success", "--tests-dir", str(tests),
            "--baseline-dir", str(tmp_path), "--max-items", "5", "--max-message-chars", "100",
            "--summary-out", str(tmp_path / "s"), "--slack-out", str(tmp_path / "k"),
            "--result-out", str(tmp_path / "r"), "--last-green-out", str(tmp_path / "l"),
        ]
    )  # fmt: skip
    assert code == sem.EXIT_UNREADABLE
    assert "--changed-files" in capsys.readouterr().out


@pytest.mark.parametrize(("colour", "emoji"), [(sem.GREEN, "🟢"), (sem.AMBER, "🟠"), (sem.RED, "🔴")])
def test_slack_bar_and_fallback_follow_the_verdict(colour, emoji):
    payload = sem.render_slack(sem.Verdict(colour=colour), CANDIDATE, None, max_items=5, colours=COLOURS)
    assert payload["text"] == f"{emoji} RC nightly 2026-10-02: {colour}"
    assert "blocks" not in payload
    [attachment] = payload["attachments"]
    assert attachment["color"] == COLOURS[colour]
    assert attachment["fallback"] == payload["text"]


def test_slack_fields_name_status_candidate_and_counts(tmp_path):
    verdict, base = _verdict(tmp_path)
    payload = sem.render_slack(verdict, CANDIDATE, base, max_items=10, colours=COLOURS)
    blocks = payload["attachments"][0]["blocks"]
    fields = [item["text"] for item in blocks[0]["fields"]]
    assert fields == [
        "*Status*\n*RED*",
        "*Night*\n2026-10-02",
        "*Candidate*\n`stable-2026.10.3`",
        "*Digest*\n`sha256:cccccccccccc`",
        f"*Commit*\n<{CANDIDATE.commit_url}|0123456789ab>",
        f"*Tests*\n{verdict.passed}/{verdict.total} passed",
        f"*Regressions*\n{len(verdict.of(sem.CLASS_REGRESSION))}",
        f"*In production*\n{len(verdict.of(sem.CLASS_IN_PRODUCTION))}",
        f"*Not compared*\n{len(verdict.of(sem.CLASS_NOT_COMPARED))}",
        f"*Known*\n{len(verdict.known_failing)}",
    ]
    assert blocks[-1]["text"]["text"] == "<https://github.com/o/r/actions/runs/9|night run>"
    texts = "\n".join(block["text"]["text"] for block in blocks[1:])
    assert "`test_smoke.py::test_health`" in texts


def test_slack_limits_hold_for_a_long_failure_list():
    failures = [
        sem.Failure(f"test_long.py::test_{n}_" + "x" * 300, "boom", cls, sem.REASON_CHANGED)
        for n in range(400)
        for cls in (sem.CLASS_REGRESSION, sem.CLASS_IN_PRODUCTION, sem.CLASS_NOT_COMPARED)
    ]
    verdict = sem.Verdict(colour=sem.RED, failures=failures, unfinished=["tests: " + "y" * 5000])
    payload = sem.render_slack(verdict, CANDIDATE, None, max_items=400, colours=COLOURS)
    [attachment] = payload["attachments"]
    blocks = attachment["blocks"]
    assert attachment["color"] == COLOURS[sem.RED]
    assert len(blocks) <= 50
    assert len(blocks[0]["fields"]) <= 10
    assert all(len(item["text"]) <= 2000 for item in blocks[0]["fields"])
    assert all(len(block["text"]["text"]) <= 3000 for block in blocks[1:])
    assert blocks[-1]["text"]["text"] == "<https://github.com/o/r/actions/runs/9|night run>"


def test_cli_refuses_a_colour_that_is_not_hex(tmp_path):
    with pytest.raises(SystemExit):
        sem.main(
            [
                "--night", "n", "--candidate-tag", "t", "--candidate-digest", "d", "--candidate-commit", "c",
                "--run-url", "u", "--commit-url", "c", "--slack-green", "green", "--slack-amber", "#ECB22E",
                "--slack-red", "#E01E5A", "--tests-result", "success", "--tests-dir", str(tmp_path),
                "--max-items", "5", "--max-message-chars", "100",
                "--summary-out", str(tmp_path / "s"), "--slack-out", str(tmp_path / "k"),
                "--result-out", str(tmp_path / "r"), "--last-green-out", str(tmp_path / "l"),
            ]
        )  # fmt: skip
