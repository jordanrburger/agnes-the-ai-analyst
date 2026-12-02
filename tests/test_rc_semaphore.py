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
    "path",
    [
        "tests/remote/test_smoke.py",
        "tests/remote/ui/test_pages.py",
        "tests/remote/known_issues.yaml",
        "tests/remote/domains.yaml",
    ],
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


SHARDS = ("api", "ui")
API_PASS = [_case("test_smoke", "test_a")]
UI_PASS = [_case("test_ui_pages", "test_home")]
PASS_RUN = {"pytest_exit": "0", "scan": "clean"}
FAIL_RUN = {"pytest_exit": "1", "scan": "clean"}


def _write(path: Path, content: str | dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")


def _stages(
    root: Path,
    *,
    candidate: dict[str, list[str]] | None = None,
    baseline: dict[str, list[str]] | None = None,
    rerun_candidate: list[str] | None = None,
    rerun_baseline: list[str] | None = None,
    prev: tuple[str, ...] = ("test_smoke.py::test_a", "test_smoke.py::test_b"),
    upgrade: dict | None = None,
    compare: dict | None = None,
    readiness: dict | None = None,
    known: str | None = None,
    culprits: dict | None = None,
    outcomes: dict[tuple[str, str], dict | None] | None = None,
) -> Path:
    passing = [_case("test_smoke", "test_a"), _case("test_smoke", "test_b")]
    cand = {"api": passing, "ui": UI_PASS} if candidate is None else candidate
    base = {"api": passing, "ui": UI_PASS} if baseline is None else baseline
    _write(root / "s0" / "readiness.json", {"ok": True} if readiness is None else readiness)
    _write(root / "s1" / "compare.json", {"equal": True, "differing": []} if compare is None else compare)
    _write(root / "s2" / "upgrade.json", {"ok": True, "checks": []} if upgrade is None else upgrade)
    _write(root / "prev_release_nodes.txt", "\n".join(f"tests/remote/{node}" for node in prev) + "\n")
    for instance, runs in (("candidate", cand), ("baseline", base)):
        for shard in SHARDS:
            outcome = (outcomes or {}).get(
                (instance, shard), FAIL_RUN if any("<failure" in c for c in runs.get(shard, [])) else PASS_RUN
            )
            if outcome is not None:
                _write(root / "s3" / instance / shard / "outcome.json", outcome)
            if shard in runs:
                _write(root / "s3" / instance / shard / "junit.xml", _junit(runs[shard]))
    if rerun_candidate is not None:
        _write(root / "s4" / "rerun" / "candidate" / "api" / "junit.xml", _junit(rerun_candidate))
    if rerun_baseline is not None:
        _write(root / "s4" / "rerun" / "baseline" / "api" / "junit.xml", _junit(rerun_baseline))
    if known is not None:
        _write(root / "known_issues.yaml", known)
    if culprits is not None:
        _write(root / "l2-culprits.json", culprits)
    return root


def _final_of(root: Path):
    return sem.final_verdict(root, expected_shards=SHARDS)


def _failing(module: str = "test_cli", name: str = "test_x") -> str:
    return _case(module, name, FAIL)


def test_final_all_passing_is_green(tmp_path):
    final = _final_of(_stages(tmp_path))
    assert final.verdict == "GREEN"
    assert final.counts["passed"] == 3 and final.counts["total"] == 3
    assert final.findings == []


def test_final_failed_twice_on_the_candidate_and_passed_twice_on_the_baseline_is_a_regression(tmp_path):
    prev = ("test_cli.py::test_x",)
    root = _stages(
        tmp_path,
        candidate={"api": [_failing()], "ui": UI_PASS},
        baseline={"api": [_case("test_cli", "test_x")], "ui": UI_PASS},
        rerun_candidate=[_failing(), _failing()],
        rerun_baseline=[_case("test_cli", "test_x"), _case("test_cli", "test_x")],
        prev=prev,
    )
    final = _final_of(root)
    assert final.verdict == "RED"
    assert final.counts["regression"] == 1
    assert [f.key for f in final.of("regression")] == ["test_cli.py::test_x"]


def test_final_failing_on_both_in_the_previous_release_is_pre_existing_and_amber(tmp_path):
    root = _stages(
        tmp_path,
        candidate={"api": [_failing()], "ui": UI_PASS},
        baseline={"api": [_failing()], "ui": UI_PASS},
        rerun_candidate=[_failing(), _failing()],
        rerun_baseline=[_failing(), _failing()],
        prev=("test_cli.py::test_x",),
    )
    final = _final_of(root)
    assert final.verdict == "AMBER"
    assert final.counts["pre_existing"] == 1


def test_final_a_test_absent_from_the_previous_release_that_fails_on_both_is_new_coverage_and_amber(tmp_path):
    root = _stages(
        tmp_path,
        candidate={"api": [_failing()], "ui": UI_PASS},
        baseline={"api": [_failing()], "ui": UI_PASS},
        rerun_candidate=[_failing(), _failing()],
        rerun_baseline=[_failing(), _failing()],
    )
    final = _final_of(root)
    assert final.verdict == "AMBER"
    assert final.counts["new_coverage"] == 1 and final.counts["pre_existing"] == 0


def test_final_a_new_test_that_passes_on_the_baseline_is_still_a_regression(tmp_path):
    root = _stages(
        tmp_path,
        candidate={"api": [_failing()], "ui": UI_PASS},
        baseline={"api": [_case("test_cli", "test_x")], "ui": UI_PASS},
        rerun_candidate=[_failing(), _failing()],
        rerun_baseline=[_case("test_cli", "test_x"), _case("test_cli", "test_x")],
    )
    assert _final_of(root).verdict == "RED"


def test_final_a_failure_that_passes_on_the_rerun_is_flaky_and_green(tmp_path):
    root = _stages(
        tmp_path,
        candidate={"api": [_failing()], "ui": UI_PASS},
        baseline={"api": [_case("test_cli", "test_x")], "ui": UI_PASS},
        rerun_candidate=[_failing(), _case("test_cli", "test_x")],
        rerun_baseline=[_case("test_cli", "test_x"), _case("test_cli", "test_x")],
        prev=("test_cli.py::test_x",),
    )
    final = _final_of(root)
    assert final.verdict == "GREEN"
    assert final.counts["flaky"] == 1
    assert [f.cls for f in final.findings] == ["flaky"]


def test_final_known_failing_counts_and_known_now_passing_is_amber(tmp_path):
    known = "test_auth_guards.py::test_known:\n  issue: TEAG-1\n  note: one\ntest_smoke.py::test_a:\n  issue: TEAG-2\n  note: two\n"
    xfail_api = [_case("test_smoke", "test_a"), _case("test_auth_guards", "test_known", XFAIL)]
    root = _stages(
        tmp_path, candidate={"api": xfail_api, "ui": UI_PASS}, baseline={"api": xfail_api, "ui": UI_PASS}, known=known
    )
    final = _final_of(root)
    assert final.verdict == "AMBER"
    assert final.counts["known"] == 1 and final.counts["known_now_passing"] == 1


@pytest.mark.parametrize(
    ("rerun_outcome", "baseline_outcome", "verdict", "cls", "reason"),
    [
        pytest.param(FAIL, XFAIL, "RED", "regression", sem.REASON_OUTSIDE_KNOWN_ISSUE, id="fails-outside-again"),
        pytest.param(XFAIL, XFAIL, "GREEN", "flaky", sem.REASON_KNOWN_WAY_ON_RERUN, id="known-way-on-rerun"),
        pytest.param(
            XFAIL, "", "RED", "regression", sem.REASON_KNOWN_PASSES_ON_BASELINE, id="known-way-baseline-passes"
        ),
    ],
)
def test_final_a_known_test_failing_outside_its_match_then_the_known_way(
    tmp_path, rerun_outcome, baseline_outcome, verdict, cls, reason
):
    known = "test_cli.py::test_x:\n  issue: TEAG-1\n  note: one\n"
    root = _stages(
        tmp_path,
        candidate={"api": [_failing()], "ui": UI_PASS},
        baseline={"api": [_case("test_cli", "test_x", baseline_outcome)], "ui": UI_PASS},
        rerun_candidate=[_case("test_cli", "test_x", rerun_outcome), _case("test_cli", "test_x", rerun_outcome)],
        rerun_baseline=[_case("test_cli", "test_x", baseline_outcome), _case("test_cli", "test_x", baseline_outcome)],
        prev=("test_cli.py::test_x",),
        known=known,
    )
    final = _final_of(root)
    assert final.verdict == verdict
    assert final.of(cls)[0].reason == reason


def test_final_a_known_test_that_xfails_on_the_candidate_and_passes_on_the_baseline_is_a_regression(tmp_path):
    known = "test_smoke.py::test_a:\n  issue: TEAG-1\n  note: one\n"
    xfailed = [_case("test_smoke", "test_a", XFAIL), _case("test_smoke", "test_b")]
    final = _final_of(_stages(tmp_path, candidate={"api": xfailed, "ui": UI_PASS}, known=known))
    assert final.verdict == "RED"
    assert final.of("regression")[0].reason == sem.REASON_KNOWN_PASSES_ON_BASELINE
    assert final.counts["known"] == 0


def test_final_an_intermittent_known_issue_is_neither_a_regression_nor_now_passing(tmp_path):
    known = "test_smoke.py::test_a:\n  issue: TEAG-1\n  note: one\n  match: one\n  intermittent: true\n"
    xfailed = [_case("test_smoke", "test_a", XFAIL), _case("test_smoke", "test_b")]
    final = _final_of(_stages(tmp_path, candidate={"api": xfailed, "ui": UI_PASS}, known=known))
    assert final.verdict == "GREEN"
    assert not final.of("regression")
    assert final.counts["known"] == 1
    passing = _final_of(_stages(tmp_path / "passing", known=known))
    assert passing.counts["known_now_passing"] == 0


def test_final_a_failed_upgrade_is_red(tmp_path):
    upgrade = {"ok": False, "checks": [{"name": "grants", "ok": False, "detail": "a grant was lost"}]}
    final = _final_of(_stages(tmp_path, upgrade=upgrade))
    assert final.verdict == "RED"
    assert final.counts["upgrade"] == 1


@pytest.mark.parametrize(
    ("override", "stage"),
    [
        pytest.param({"readiness": {"ok": False, "detail": "rc-qa runs another build"}}, "S0", id="not-ready"),
        pytest.param({"compare": {"equal": False, "differing": ["engine"]}}, "S1", id="fingerprints-differ"),
        pytest.param(
            {"outcomes": {("candidate", "api"): {"pytest_exit": "", "scan": "clean"}}}, "S3", id="shard-timeout"
        ),
        pytest.param(
            {"outcomes": {("candidate", "ui"): {"pytest_exit": "1", "scan": "deleted"}}}, "S3", id="scan-deleted"
        ),
        pytest.param(
            {"upgrade": {"ok": True, "checks": [], "junit": "upgrade-junit.xml"}},
            "S2",
            id="named-upgrade-junit-missing",
        ),
    ],
)
def test_final_an_unfinished_stage_is_no_verdict_never_red(tmp_path, override, stage):
    root = _stages(tmp_path, candidate={"api": [_failing()], "ui": UI_PASS}, **override)
    final = _final_of(root)
    assert final.verdict == "NO_VERDICT"
    assert final.stage_unfinished == stage


BASELINE_ONLY_UNFINISHED = [
    pytest.param({"outcomes": {("baseline", "ui"): {"pytest_exit": "", "scan": "clean"}}}, id="baseline-timeout"),
    pytest.param({"outcomes": {("baseline", "ui"): None}}, id="baseline-without-outcome"),
    pytest.param({"baseline": {"api": API_PASS, "ui": [_case("test_ui", "test_x", SKIP)]}}, id="baseline-all-skipped"),
    pytest.param({"baseline": {"api": API_PASS, "ui": []}}, id="baseline-without-tests"),
]


@pytest.mark.parametrize("override", BASELINE_ONLY_UNFINISHED)
def test_final_a_baseline_only_unfinished_shard_still_gives_a_verdict_capped_at_amber(tmp_path, override):
    final = _final_of(_stages(tmp_path, **override))
    assert final.verdict == "AMBER"
    assert final.stage_unfinished == ""
    assert [step.split(":")[0:2] for step in final.unfinished] == [["S3", " baseline/ui"]]
    assert sem.BASELINE_UNFINISHED_NOTE in final.notes


def test_final_a_baseline_only_unfinished_shard_still_finds_a_regression_through_the_rerun(tmp_path):
    root = _stages(
        tmp_path,
        candidate={"api": [_failing()], "ui": UI_PASS},
        rerun_candidate=[_failing(), _failing()],
        rerun_baseline=[_case("test_cli", "test_x"), _case("test_cli", "test_x")],
        prev=("test_cli.py::test_x",),
        outcomes={("baseline", "api"): {"pytest_exit": "", "scan": "clean"}},
    )
    final = _final_of(root)
    assert final.verdict == "RED"
    assert [f.key for f in final.of("regression")] == ["test_cli.py::test_x"]


def test_final_a_baseline_only_unfinished_shard_without_a_baseline_rerun_is_s4_no_verdict(tmp_path):
    root = _stages(
        tmp_path,
        candidate={"api": [_failing()], "ui": UI_PASS},
        rerun_candidate=[_failing(), _failing()],
        prev=("test_cli.py::test_x",),
        outcomes={("baseline", "api"): {"pytest_exit": "", "scan": "clean"}},
    )
    final = _final_of(root)
    assert final.verdict == "NO_VERDICT" and final.stage_unfinished == "S4"
    assert [step.split(":")[0] for step in final.unfinished] == ["S4", "S3"]
    assert sem.BASELINE_UNFINISHED_NOTE not in final.notes


def test_shard_finished_accepts_only_a_shard_the_verdict_accepts(tmp_path):
    root = _stages(tmp_path, outcomes={("baseline", "api"): {"pytest_exit": "", "scan": "clean"}})
    assert sem.main(["shard-finished", str(root / "s3" / "candidate" / "api")]) == 0
    assert sem.main(["shard-finished", str(root / "s3" / "baseline" / "api")]) == 1


def test_final_an_unfinished_candidate_shard_is_no_verdict_and_names_the_baseline_too(tmp_path):
    outcomes = {
        ("candidate", "api"): {"pytest_exit": "", "scan": "clean"},
        ("baseline", "ui"): {"pytest_exit": "", "scan": "clean"},
    }
    final = _final_of(_stages(tmp_path, outcomes=outcomes))
    assert final.verdict == "NO_VERDICT"
    assert [step.split(":")[1] for step in final.unfinished] == [" candidate/api", " baseline/ui"]


def test_final_a_missing_stage_record_is_no_verdict(tmp_path):
    root = _stages(tmp_path)
    (root / "s2" / "upgrade.json").unlink()
    assert _final_of(root).stage_unfinished == "S2"
    (root / "prev_release_nodes.txt").unlink()
    assert _final_of(root).stage_unfinished == "S0"


def test_final_candidate_failures_without_a_rerun_report_are_no_verdict(tmp_path):
    root = _stages(tmp_path, candidate={"api": [_failing()], "ui": UI_PASS}, rerun_candidate=[_failing()])
    final = _final_of(root)
    assert final.verdict == "NO_VERDICT"
    assert final.stage_unfinished == "S4"


def test_final_reruns_are_read_from_every_shard_and_need_a_result_on_both_instances(tmp_path):
    prev = ("test_cli.py::test_x", "test_smoke.py::test_a")
    root = _stages(
        tmp_path,
        candidate={"api": [_failing(), _failing("test_smoke", "test_a")], "ui": UI_PASS},
        baseline={"api": [_case("test_cli", "test_x"), _case("test_smoke", "test_a")], "ui": UI_PASS},
        rerun_candidate=[_failing(), _failing()],
        rerun_baseline=[_case("test_cli", "test_x")] * 2,
        prev=prev,
    )
    rerun_dir = root / "s4" / "rerun"
    _write(rerun_dir / "candidate" / "ui" / "junit.xml", _junit([_failing("test_smoke", "test_a")] * 2))
    missing = _final_of(root)
    assert missing.verdict == "NO_VERDICT"
    assert missing.unfinished == ["S4: the baseline re-run report has no result for test_smoke.py::test_a"]
    _write(rerun_dir / "baseline" / "ui" / "junit.xml", _junit([_case("test_smoke", "test_a")] * 2))
    final = _final_of(root)
    assert final.verdict == "RED"
    assert sorted(f.key for f in final.of("regression")) == ["test_cli.py::test_x", "test_smoke.py::test_a"]


def test_final_a_failure_the_baseline_already_failed_needs_no_baseline_rerun(tmp_path):
    root = _stages(
        tmp_path,
        candidate={"api": [_failing()], "ui": UI_PASS},
        baseline={"api": [_failing()], "ui": UI_PASS},
        rerun_candidate=[_failing(), _failing()],
        prev=("test_cli.py::test_x",),
    )
    final = _final_of(root)
    assert final.verdict == "AMBER"
    assert [f.key for f in final.of("pre_existing")] == ["test_cli.py::test_x"]


def test_final_ui_variants_of_one_page_make_one_finding(tmp_path):
    ids = ["chromium-1440-home", "firefox-1440-home", "webkit-1440-home", "chromium-1440-profile"]
    cases = [_case("ui.test_pages", f"test_axe[{variant}]", FAIL) for variant in ids]
    root = _stages(
        tmp_path,
        candidate={"api": API_PASS, "ui": cases},
        baseline={"api": API_PASS, "ui": cases},
        rerun_candidate=cases + cases,
        rerun_baseline=cases + cases,
        prev=tuple(f"ui/test_pages.py::test_axe[{variant}]" for variant in ids),
    )
    final = _final_of(root)
    assert final.counts["pre_existing"] == 4
    keys = sorted(f.key for f in final.findings)
    assert keys == ["ui/test_pages.py::test_axe[home]", "ui/test_pages.py::test_axe[profile]"]
    home = next(f for f in final.findings if f.key.endswith("[home]"))
    assert sorted(home.variants) == ["chromium-1440", "firefox-1440", "webkit-1440"]


def test_final_an_l2_culprit_is_attached_to_the_finding(tmp_path):
    root = _stages(
        tmp_path,
        candidate={"api": [_failing()], "ui": UI_PASS},
        baseline={"api": [_case("test_cli", "test_x")], "ui": UI_PASS},
        rerun_candidate=[_failing(), _failing()],
        rerun_baseline=[_case("test_cli", "test_x")] * 2,
        prev=("test_cli.py::test_x",),
        culprits={"test_cli.py::test_x": {"pr": "#12", "sha": "abc", "url": "https://example.test/pr/12"}},
    )
    assert _final_of(root).of("regression")[0].culprit == {
        "pr": "#12",
        "sha": "abc",
        "url": "https://example.test/pr/12",
    }


def _run_verdict(root: Path, tmp_path: Path, monkeypatch, *extra: str):
    tmp_path.mkdir(parents=True, exist_ok=True)
    github_output = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(github_output))
    out = tmp_path / "out"
    out.mkdir()
    argv = [
        "verdict",
        "--stages-dir",
        str(root),
        "--expected-shard",
        "api",
        "--expected-shard",
        "ui",
        "--candidate-tag",
        CANDIDATE.tag,
        "--candidate-digest",
        CANDIDATE.digest,
        "--candidate-commit",
        CANDIDATE.commit,
        "--run-url",
        "https://example.test/run/1",
        "--commit-url",
        "https://example.test/commit/1",
        "--slack-green",
        "#2EB67D",
        "--slack-amber",
        "#ECB22E",
        "--slack-red",
        "#E01E5A",
        "--slack-none",
        "#9E9E9E",
        "--max-items",
        "5",
        "--max-message-chars",
        "120",
        "--summary-out",
        str(out / "summary.md"),
        "--slack-out",
        str(out / "slack.json"),
        "--result-out",
        str(out / "result.json"),
        "--last-green-out",
        str(out / "last-green.json"),
        *extra,
    ]
    code = sem.main(argv)
    return code, out, github_output


def test_final_cli_writes_the_outputs_for_a_red_verdict_and_redacts_secrets(tmp_path, monkeypatch):
    leaking = _case("test_cli", "test_x", f'<failure message="503 for Authorization: Bearer {FAKE_JWT}">t</failure>')
    root = _stages(
        tmp_path / "stages",
        candidate={"api": [leaking], "ui": UI_PASS},
        baseline={"api": [_case("test_cli", "test_x")], "ui": UI_PASS},
        rerun_candidate=[leaking, leaking],
        rerun_baseline=[_case("test_cli", "test_x")] * 2,
        prev=("test_cli.py::test_x",),
    )
    code, out, github_output = _run_verdict(root, tmp_path, monkeypatch)
    assert code == 0
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert summary.startswith(f"## Release regression {CANDIDATE.tag}: RED")
    assert FAKE_JWT not in summary and FAKE_JWT not in (out / "slack.json").read_text(encoding="utf-8")
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    assert result["verdict"] == "RED" and result["counts"]["regression"] == 1
    assert github_output.read_text(encoding="utf-8").splitlines() == ["verdict=RED", "telemetry_status=error"]
    assert not (out / "last-green.json").exists()
    assert json.loads((out / "slack.json").read_text(encoding="utf-8"))["text"].endswith(f"{CANDIDATE.tag}: RED")


def test_final_cli_green_records_the_last_green_and_no_verdict_names_the_stage(tmp_path, monkeypatch):
    code, out, github_output = _run_verdict(_stages(tmp_path / "green"), tmp_path / "g", monkeypatch)
    assert code == 0
    assert json.loads((out / "last-green.json").read_text(encoding="utf-8"))["tag"] == CANDIDATE.tag
    assert "telemetry_status=info" in github_output.read_text(encoding="utf-8")
    root = _stages(tmp_path / "unfinished", compare={"equal": False, "differing": ["engine"]})
    code, out, github_output = _run_verdict(root, tmp_path / "n", monkeypatch)
    assert code == 0
    assert (out / "summary.md").read_text(encoding="utf-8").splitlines()[0].endswith("(S1)")
    assert github_output.read_text(encoding="utf-8").splitlines() == ["verdict=NO_VERDICT", "telemetry_status=error"]
    assert not (out / "last-green.json").exists()


def test_final_a_candidate_not_ready_names_only_s0_and_shows_no_counts(tmp_path, monkeypatch):
    root = tmp_path / "stages"
    _write(root / "s0" / "readiness.json", {"ok": False, "detail": "the candidate carries no shards"})
    final = _final_of(root)
    assert final.verdict == "NO_VERDICT" and sem.tests_did_not_run(final)
    assert [line.split(":")[0] for line in final.unfinished] == ["S0"]
    code, out, _ = _run_verdict(root, tmp_path / "o", monkeypatch)
    assert code == 0
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert not any(title in summary for title in sem.FINDING_TITLE.values())
    _, green, _ = _run_verdict(_stages(tmp_path / "green"), tmp_path / "g", monkeypatch)

    def fields(directory: Path) -> list:
        return json.loads((directory / "slack.json").read_text(encoding="utf-8"))["attachments"][0]["blocks"][0][
            "fields"
        ]

    def counts(directory: Path) -> list[str]:
        return [field["text"] for field in fields(directory) if field["text"].split("\n")[-1].isdigit()]

    assert counts(green) and not counts(out)


def test_final_without_the_upgrade_check_a_missing_s2_record_is_not_unfinished(tmp_path):
    root = _stages(tmp_path)
    (root / "s2" / "upgrade.json").unlink()
    assert sem.final_verdict(root, expected_shards=SHARDS).stage_unfinished == "S2"
    final = sem.final_verdict(root, expected_shards=SHARDS, upgrade_enabled=False)
    assert final.verdict == "GREEN"
    assert sem.UPGRADE_NOT_ENABLED_NOTE in final.notes
