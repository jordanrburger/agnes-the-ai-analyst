from __future__ import annotations

import base64
import importlib.util
import json
import subprocess
import sys
import textwrap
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


summ = _load("rc_summarize_junit_under_test", "scripts/rc/summarize_junit.py")


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


FAKE_JWT = f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64({'sub': 'u-1', 'typ': 'pat'})}.c2lnbmF0dXJlLW5vdC1yZWFs"

JUNIT = f"""<?xml version="1.0" encoding="utf-8"?>
<testsuites name="pytest tests"><testsuite name="pytest" tests="9">
<testcase classname="tests.remote.test_smoke" name="test_version"/>
<testcase classname="tests.remote.test_smoke" name="test_health">
  <failure message="AssertionError: expected 200, got 503 for Authorization: Bearer {FAKE_JWT}">trace</failure>
</testcase>
<testcase classname="tests.remote.test_auth_guards" name="test_known_alpha">
  <skipped type="pytest.xfail" message="known: F-101"/>
</testcase>
<testcase classname="tests.remote.test_query_guards" name="test_known_beta">
  <failure message="assert 200 == 403">trace</failure>
</testcase>
<testcase classname="tests.remote.test_auth_guards" name="test_known_gamma"/>
<testcase classname="tests.remote.test_rbac_matrix.TestMatrix" name="test_cell[analyst-t1-rest]"/>
<testcase classname="tests.remote.test_chat_stream" name="test_long_answer">
  <skipped type="pytest.skip" message="AGNES_RC_LLM is not 1">skip</skipped>
</testcase>
<testcase classname="tests.remote.test_chat_stream" name="test_other">
  <skipped type="pytest.skip" message="AGNES_RC_LLM is not 1">skip</skipped>
</testcase>
<testcase classname="tests.remote.test_route_sweep" name="test_routes">
  <error message="failed on setup with &quot;RuntimeError: seed failed ticket=abcdefghijklmnopq&quot;">trace</error>
</testcase>
</testsuite></testsuites>
"""

KNOWN = {
    "test_auth_guards.py::test_known_alpha": {"finding": "F-101", "issue": "", "note": "known alpha"},
    "test_query_guards.py::test_known_beta": {"finding": "F-102", "issue": "https://example.com/i/1"},
    "test_auth_guards.py::test_known_gamma": {"issue": "TEAG-103", "note": "gamma"},
}


@pytest.fixture
def junit_file(tmp_path: Path) -> Path:
    path = tmp_path / "junit.xml"
    path.write_text(JUNIT, encoding="utf-8")
    return path


@pytest.fixture
def known_file(tmp_path: Path) -> Path:
    path = tmp_path / "known_issues.yaml"
    lines = []
    for key, value in KNOWN.items():
        lines.append(f'"{key}":')
        lines.extend(f"  {k}: {json.dumps(v)}" for k, v in value.items())
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = summ.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.mark.parametrize(
    ("classname", "name", "expected"),
    [
        ("tests.remote.test_smoke", "test_version", "test_smoke.py::test_version"),
        ("tests.remote.test_rbac_matrix.TestMatrix", "test_cell[a]", "test_rbac_matrix.py::TestMatrix::test_cell[a]"),
        ("remote.sub.test_x", "test_y", "sub/test_x.py::test_y"),
        ("test_sample", "test_pass", "test_sample.py::test_pass"),
        ("", "test_bare", "test_bare"),
    ],
)
def test_node_id_is_relative_to_tests_remote(classname: str, name: str, expected: str) -> None:
    assert summ.node_id(classname, name) == expected


def test_messages_are_redacted(junit_file: Path, known_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, out, _ = _run(["--junit", str(junit_file), "--known", str(known_file)], capsys)
    assert FAKE_JWT not in out
    assert "abcdefghijklmnopq" not in out
    assert "[redacted: " in out
    assert summ.scanner.find_secrets(out) == []


def test_without_known_every_failure_is_new(junit_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, out, _ = _run(["--junit", str(junit_file)], capsys)
    assert out.splitlines()[0] == "## RC regression: unknown · 3/9 passed"
    assert "**New failures (not in known issues): 3**" in out
    assert "<b>Known issues still failing: 1</b>" in out
    assert "- `test_auth_guards.py::test_known_alpha` → known: F-101" in out
    assert "**Known issues now passing (remove from list?): 0**" in out
    assert "Run: n/a" in out


def test_known_key_names_the_exact_node_like_the_collection_hook(tmp_path: Path) -> None:
    known = {"test_rbac_matrix.py::TestMatrix::test_cell": summ.KnownIssue(finding="C2-F1")}
    assert summ.match_known("test_rbac_matrix.py::TestMatrix::test_cell[analyst-t1-rest]", known) is None
    assert summ.match_known("test_rbac_matrix.py::TestMatrix::test_cell", known) is not None


def test_long_message_is_truncated_and_markup_is_neutralised(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    junit = tmp_path / "j.xml"
    message = "<img src=x> `code` " + "y" * 400
    junit.write_text(
        f'<testsuite><testcase classname="tests.remote.test_a" name="test_b">'
        f'<failure message="{message.replace("<", "&lt;").replace(">", "&gt;")}"/></testcase></testsuite>',
        encoding="utf-8",
    )
    _, out, _ = _run(["--junit", str(junit), "--max-message-chars", "40"], capsys)
    line = next(line for line in out.splitlines() if line.startswith("- `test_a.py::test_b`"))
    assert "<img" not in line
    assert "`code`" not in line
    assert line.endswith("…")
    assert len(line.split(": ", 1)[1]) == 40


@pytest.mark.parametrize(
    "content",
    [
        "- a\n- b\n",
        '"x.py::t": {"issue": ""}\n',
        "a: [\n",
        '"x.py::t": {"issue": "TEAG-1", "note": "n", "match": "("}\n',
    ],
)
def test_invalid_known_file_exits_two(
    junit_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    known = tmp_path / "known.yaml"
    known.write_text(content, encoding="utf-8")
    code, _, _ = _run(["--junit", str(junit_file), "--known", str(known)], capsys)
    assert code == 2


@pytest.fixture(scope="module")
def real_pytest_junit(tmp_path_factory: pytest.TempPathFactory) -> Path:
    workdir = tmp_path_factory.mktemp("real_junit")
    (workdir / "test_sample.py").write_text(
        textwrap.dedent(
            """
            import pytest

            def test_pass():
                pass

            def test_fail():
                assert 1 == 2, "boom"

            @pytest.mark.skip(reason="flag off")
            def test_skip():
                pass

            @pytest.mark.xfail(strict=False, reason="known: F-102")
            def test_xfail():
                assert False

            @pytest.mark.xfail(strict=False, reason="known: F-103")
            def test_xpass():
                pass
            """
        ),
        encoding="utf-8",
    )
    (workdir / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    junit = workdir / "junit.xml"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "no:xdist",
            f"--junitxml={junit}",
            "test_sample.py",
        ],
        cwd=workdir,
        capture_output=True,
        check=False,
        timeout=60,
    )
    return junit


def test_real_pytest_junit_outcomes(real_pytest_junit: Path) -> None:
    outcomes = {case.node_id: case.outcome for case in summ.parse_junit(real_pytest_junit)}
    assert outcomes == {
        "test_sample.py::test_pass": "passed",
        "test_sample.py::test_fail": "failed",
        "test_sample.py::test_skip": "skipped",
        "test_sample.py::test_xfail": "xfailed",
        "test_sample.py::test_xpass": "passed",
    }


def test_real_pytest_xpass_of_known_issue_is_reported_as_now_passing(real_pytest_junit: Path) -> None:
    known = {
        "test_sample.py::test_xfail": summ.KnownIssue(finding="F-102"),
        "test_sample.py::test_xpass": summ.KnownIssue(finding="F-103"),
    }
    summary = summ.summarize(summ.parse_junit(real_pytest_junit), known)
    assert [case.node_id for case in summary.new_failures] == ["test_sample.py::test_fail"]
    assert [(case.node_id, label) for case, label in summary.known_failing] == [
        ("test_sample.py::test_xfail", "known: F-102")
    ]
    assert [(case.node_id, entry.label) for case, entry in summary.known_passing] == [
        ("test_sample.py::test_xpass", "F-103")
    ]
    assert dict(summary.skipped) == {"flag off": 1}


GOLDEN_WITHOUT_BASELINE = (
    "## RC regression: 1.4.0 · 3/9 passed\n"
    "\n"
    "**New failures (not in known issues): 3**\n"
    "\n"
    "- `test_smoke.py::test_health`: AssertionError: expected 200, got 503 for Authorization: Bearer [redacted: jwt]\n"
    "- `test_query_guards.py::test_known_beta`: assert 200 == 403\n"
    '- `test_route_sweep.py::test_routes`: failed on setup with "RuntimeError: seed failed '
    'ticket=[redacted: credential-assignment]"\n'
    "\n"
    "<details><summary><b>Known issues still failing: 1</b></summary>\n"
    "\n"
    "- `test_auth_guards.py::test_known_alpha` → known: F-101\n"
    "\n"
    "</details>\n"
    "\n"
    "**Known issues now passing (remove from list?): 1**\n"
    "\n"
    "- `test_auth_guards.py::test_known_gamma` → TEAG-103: fixed? remove from known_issues.yaml\n"
    "\n"
    "**Skipped: 2**\n"
    "\n"
    "- 2 × AGNES_RC_LLM is not 1\n"
    "\n"
    "Run: https://ci/1\n"
    "Informational: this regression never blocks the release.\n"
)


def test_output_without_baseline_is_unchanged(
    junit_file: Path, known_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = _run(
        ["--junit", str(junit_file), "--known", str(known_file), "--version", "1.4.0", "--run-url", "https://ci/1"],
        capsys,
    )
    assert code == 0
    assert out == GOLDEN_WITHOUT_BASELINE


RC_JUNIT = f"""<testsuites><testsuite name="pytest">
<testcase classname="tests.remote.test_a" name="test_reg"><failure message="leak Bearer {FAKE_JWT}"/></testcase>
<testcase classname="tests.remote.test_a" name="test_pre"><failure message="assert 500 == 200"/></testcase>
<testcase classname="tests.remote.test_a" name="test_new"><error message="new route 404"/></testcase>
<testcase classname="tests.remote.test_a" name="test_base_skip"><failure message="flag on only"/></testcase>
<testcase classname="tests.remote.test_a" name="test_fixed"/>
<testcase classname="tests.remote.test_a" name="test_fixed_known"/>
<testcase classname="tests.remote.test_a" name="test_ok"/>
<testcase classname="tests.remote.test_k" name="test_known_pre"><skipped type="pytest.xfail" message="known: F-102"/></testcase>
<testcase classname="tests.remote.test_k" name="test_known_reg"><skipped type="pytest.xfail" message="known: R1"/></testcase>
<testcase classname="tests.remote.test_k" name="test_known_new"><skipped type="pytest.xfail" message="known: C4-001"/></testcase>
<testcase classname="tests.remote.test_s" name="test_llm"><skipped message="AGNES_RC_LLM is not 1"/></testcase>
</testsuite></testsuites>
"""

BASELINE_JUNIT = """<testsuites><testsuite name="pytest">
<testcase classname="tests.remote.test_a" name="test_reg"/>
<testcase classname="tests.remote.test_a" name="test_pre"><failure message="assert 500 == 200"/></testcase>
<testcase classname="tests.remote.test_a" name="test_base_skip"><skipped message="flag off"/></testcase>
<testcase classname="tests.remote.test_a" name="test_fixed"><failure message="boom"/></testcase>
<testcase classname="tests.remote.test_a" name="test_fixed_known"><skipped type="pytest.xfail" message="known: F-103"/></testcase>
<testcase classname="tests.remote.test_a" name="test_ok"/>
<testcase classname="tests.remote.test_k" name="test_known_pre"><skipped type="pytest.xfail" message="known: F-102"/></testcase>
<testcase classname="tests.remote.test_k" name="test_known_reg"/>
<testcase classname="tests.remote.test_s" name="test_llm"><skipped message="AGNES_RC_LLM is not 1"/></testcase>
</testsuite></testsuites>
"""

BASELINE_KNOWN = {
    "test_a.py::test_fixed_known": {"finding": "F-103"},
    "test_k.py::test_known_pre": {"finding": "F-102"},
    "test_k.py::test_known_reg": {"finding": "R1"},
    "test_k.py::test_known_new": {"finding": "C4-001"},
}


@pytest.fixture
def compared(tmp_path: Path) -> dict[str, Path]:
    paths = {"rc": tmp_path / "rc.xml", "baseline": tmp_path / "baseline.xml", "known": tmp_path / "known.json"}
    paths["rc"].write_text(RC_JUNIT, encoding="utf-8")
    paths["baseline"].write_text(BASELINE_JUNIT, encoding="utf-8")
    paths["known"].write_text(json.dumps(BASELINE_KNOWN), encoding="utf-8")
    return paths


def _compared_argv(paths: dict[str, Path], *extra: str) -> list[str]:
    return [
        "--junit",
        str(paths["rc"]),
        "--known",
        str(paths["known"]),
        "--baseline-junit",
        str(paths["baseline"]),
        *extra,
    ]


def _ids(cases: list) -> list[str]:
    return [case.node_id for case in cases]


def test_compare_classifies_every_rc_failure_and_fixes(compared: dict[str, Path]) -> None:
    rc = summ.parse_junit(compared["rc"])
    summary = summ.summarize(rc, summ.load_known(compared["known"]))
    comparison = summ.compare(summary, rc, summ.parse_junit(compared["baseline"]))
    assert _ids(comparison.regressions) == ["test_a.py::test_reg"]
    assert _ids(comparison.pre_existing) == ["test_a.py::test_pre"]
    assert _ids(comparison.not_compared) == ["test_a.py::test_new", "test_a.py::test_base_skip"]
    assert _ids(comparison.fixed) == ["test_a.py::test_fixed", "test_a.py::test_fixed_known"]
    assert comparison.absent == 2


def test_a_changed_test_failing_on_both_is_not_pre_existing(compared: dict[str, Path]) -> None:
    rc = summ.parse_junit(compared["rc"])
    summary = summ.summarize(rc, summ.load_known(compared["known"]))
    comparison = summ.compare(summary, rc, summ.parse_junit(compared["baseline"]), frozenset({"test_a.py"}))
    assert _ids(comparison.regressions) == ["test_a.py::test_reg"]
    assert _ids(comparison.pre_existing) == []
    assert _ids(comparison.not_compared) == ["test_a.py::test_pre", "test_a.py::test_new", "test_a.py::test_base_skip"]


def test_an_unchanged_module_keeps_its_pre_existing_failures(compared: dict[str, Path]) -> None:
    rc = summ.parse_junit(compared["rc"])
    summary = summ.summarize(rc, summ.load_known(compared["known"]))
    comparison = summ.compare(summary, rc, summ.parse_junit(compared["baseline"]), frozenset({"test_k.py"}))
    assert _ids(comparison.pre_existing) == ["test_a.py::test_pre"]


def test_changed_tests_file_takes_git_diff_paths(
    compared: dict[str, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    changed = tmp_path / "changed.txt"
    changed.write_text("tests/remote/test_a.py\n\ntests/remote/_seed.py\n", encoding="utf-8")
    code, out, _ = _run(_compared_argv(compared, "--changed-tests", str(changed)), capsys)
    assert code == 0
    assert "<b>Pre-existing (fail on RC and on baseline): 0</b>" in out
    assert "**New failures the baseline could not run (skipped or absent there, or the test changed since): 3**" in out


def test_compared_summary_order_and_labels(compared: dict[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _run(
        _compared_argv(compared, "--version", "1.4.0", "--baseline-version", "1.3.0", "--run-url", "https://ci/2"),
        capsys,
    )
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "## RC regression: RC 1.4.0 vs baseline 1.3.0 · 3/11 passed"
    assert lines[1] == "Baseline: 3/9 passed, 2 skipped; 2 RC tests not on baseline"
    assert "**New failures (not in known issues): 4**" in lines
    headings = [
        "**Regressions (fail on RC, pass on baseline): 1**",
        "**New failures the baseline could not run (skipped or absent there, or the test changed since): 2**",
        "<details><summary><b>Pre-existing (fail on RC and on baseline): 1</b></summary>",
        "**Fixed in RC (fail on baseline, pass on RC): 2**",
        "<details><summary><b>Known issues still failing: 3 (1 pass on baseline)</b></summary>",
        "**Known issues now passing (remove from list?): 1**",
        "**Skipped: 1**",
    ]
    positions = [lines.index(heading) for heading in headings]
    assert positions == sorted(positions)
    assert lines[positions[0] + 2].startswith("- `test_a.py::test_reg`: leak Bearer [redacted: jwt]")
    assert lines[positions[1] + 2 : positions[1] + 4] == [
        "- `test_a.py::test_new`: new route 404",
        "- `test_a.py::test_base_skip`: flag on only",
    ]
    assert lines[positions[2] + 2] == "- `test_a.py::test_pre`: assert 500 == 200"
    assert lines[positions[3] + 2 : positions[3] + 4] == [
        "- `test_a.py::test_fixed`",
        "- `test_a.py::test_fixed_known`",
    ]
    assert lines[positions[4] + 2 : positions[4] + 5] == [
        "- `test_k.py::test_known_reg` → known: R1 · baseline passed: regression",
        "- `test_k.py::test_known_pre` → known: F-102 · baseline fails too",
        "- `test_k.py::test_known_new` → known: C4-001 · not on baseline",
    ]
    assert "- `test_a.py::test_fixed_known` → F-103: fixed? remove from known_issues.yaml · baseline fails too" in lines
    assert lines[-2:] == ["Run: https://ci/2", summ.INFO_LINE]


def test_baseline_that_ran_nothing_compares_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = tmp_path / "rc.xml"
    rc.write_text(RC_JUNIT, encoding="utf-8")
    baseline = tmp_path / "baseline.xml"
    cases = "".join(
        f'<testcase classname="tests.remote.test_a" name="{name}"><skipped message="AGNES_RC_URL is not set"/></testcase>'
        for name in ("test_reg", "test_pre", "test_fixed")
    )
    baseline.write_text(f"<testsuite>{cases}</testsuite>", encoding="utf-8")
    code, out, _ = _run(["--junit", str(rc), "--baseline-junit", str(baseline)], capsys)
    assert code == 0
    lines = out.splitlines()
    assert lines[1] == "**Baseline ran no tests (all skipped or none): nothing could be compared.**"
    assert "**Regressions (fail on RC, pass on baseline): 0**" in lines
    assert (
        "**New failures the baseline could not run (skipped or absent there, or the test changed since): 4**" in lines
    )
    assert "**Fixed in RC (fail on baseline, pass on RC): 0**" in lines


def test_compared_summary_is_redacted(compared: dict[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, out, _ = _run(_compared_argv(compared, "--baseline-version", f"1.3.0 {FAKE_JWT}"), capsys)
    assert FAKE_JWT not in out
    assert "[redacted: jwt]" in out
    assert summ.scanner.find_secrets(out) == []


def test_compared_summary_stays_within_sixty_lines(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc_cases, base_cases = [], []
    for i in range(30):
        for kind in ("reg", "pre", "new", "fix"):
            name = f"test_{kind}_{i}"
            if kind == "fix":
                rc_cases.append(f'<testcase classname="tests.remote.test_a" name="{name}"/>')
            else:
                rc_cases.append(
                    f'<testcase classname="tests.remote.test_a" name="{name}"><failure message="m"/></testcase>'
                )
            if kind in ("pre", "fix"):
                base_cases.append(
                    f'<testcase classname="tests.remote.test_a" name="{name}"><failure message="m"/></testcase>'
                )
            elif kind == "reg":
                base_cases.append(f'<testcase classname="tests.remote.test_a" name="{name}"/>')
        rc_cases.append(
            f'<testcase classname="tests.remote.test_k" name="test_x_{i}"><skipped type="pytest.xfail" message="k"/></testcase>'
        )
        rc_cases.append(
            f'<testcase classname="tests.remote.test_s" name="test_s_{i}"><skipped message="reason {i}"/></testcase>'
        )
    rc = tmp_path / "rc.xml"
    rc.write_text(f"<testsuite>{''.join(rc_cases)}</testsuite>", encoding="utf-8")
    baseline = tmp_path / "baseline.xml"
    baseline.write_text(f"<testsuite>{''.join(base_cases)}</testsuite>", encoding="utf-8")
    code, out, _ = _run(["--junit", str(rc), "--baseline-junit", str(baseline)], capsys)
    assert code == 0
    lines = out.splitlines()
    assert len(lines) <= 60
    regressions_at = lines.index("**Regressions (fail on RC, pass on baseline): 30**")
    assert lines[regressions_at + 2 : regressions_at + 10] == [f"- `test_a.py::test_reg_{i}`: m" for i in range(8)]
    assert lines[regressions_at + 10] == "- … and 22 more (see the junit artifact)"
    assert "**Skipped: 30**" in lines
    assert lines[-1] == summ.INFO_LINE


@pytest.mark.parametrize("content", [None, "<testsuite><testcase", "<html/>"])
def test_unreadable_baseline_exits_two(
    compared: dict[str, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str | None
) -> None:
    baseline = tmp_path / "bad_baseline.xml"
    if content is not None:
        baseline.write_text(content, encoding="utf-8")
    code, out, err = _run(["--junit", str(compared["rc"]), "--baseline-junit", str(baseline)], capsys)
    assert code == 2
    assert out == ""
    assert "bad_baseline.xml" in err


def test_a_known_test_failing_outside_its_match_regresses_against_a_known_baseline_xfail() -> None:
    known = {"test_k.py::test_known": summ.KnownIssue(issue="TEAG-1", note="n")}
    rc = [summ.Case("test_k.py::test_known", "failed", "RuntimeError: database unavailable")]
    baseline = [summ.Case("test_k.py::test_known", "xfailed", "known: TEAG-1 | AssertionError: expected 403")]
    summary = summ.summarize(rc, known)
    assert _ids(summ.compare(summary, rc, baseline).regressions) == ["test_k.py::test_known"]
    retuned = summ.compare(summary, rc, baseline, frozenset({"known_issues.yaml"}))
    assert _ids(retuned.pre_existing) == ["test_k.py::test_known"]


@pytest.mark.parametrize(
    ("node_id", "expected"),
    [
        pytest.param(
            "ui/test_pages.py::test_axe[webkit-1440-agent_builder]",
            ("ui/test_pages.py::test_axe[agent_builder]", "webkit-1440"),
            id="ui-variant",
        ),
        pytest.param(
            "tests/remote/ui/test_pages.py::test_axe[firefox-390-home]",
            ("tests/remote/ui/test_pages.py::test_axe[home]", "firefox-390"),
            id="ui-variant-with-prefix",
        ),
        pytest.param("test_cli.py::test_x[a-b-c]", ("test_cli.py::test_x[a-b-c]", ""), id="other-tests-keep-their-id"),
    ],
)
def test_ui_page_variants_group_by_function_and_page(node_id, expected):
    assert summ.group_key(node_id) == expected


def test_junit_files_merge_and_outcomes_are_listed_per_node(tmp_path):
    first = tmp_path / "a.xml"
    second = tmp_path / "b.xml"
    first.write_text(
        '<testsuites><testcase classname="tests.remote.test_cli" name="t"><failure message="x"/></testcase></testsuites>'
    )
    second.write_text('<testsuites><testcase classname="tests.remote.test_cli" name="t"/></testsuites>')
    merged = summ.parse_junit_files([first, second])
    assert summ.outcomes_by_node(merged) == {"test_cli.py::t": ["failed", "passed"]}


junit_tools = _load("rc_junit_tools_under_test", "scripts/rc/junit_tools.py")


def test_failed_node_ids_are_pytest_ids_without_repeats(tmp_path):
    first = tmp_path / "a.xml"
    second = tmp_path / "b.xml"
    first.write_text(JUNIT)
    second.write_text(JUNIT)
    ids = junit_tools.failed_node_ids([first, second])
    assert "tests/remote/test_smoke.py::test_health" in ids
    assert "tests/remote/test_smoke.py::test_version" not in ids
    assert len(ids) == len(set(ids))


def test_merged_junit_keeps_every_case_of_every_pass(tmp_path):
    first = tmp_path / "a.xml"
    second = tmp_path / "b.xml"
    first.write_text(JUNIT)
    second.write_text(JUNIT)
    merged = tmp_path / "merged.xml"
    count = junit_tools.merge([first, second], merged)
    cases = summ.parse_junit(merged)
    assert count == len(cases) == 2 * len(summ.parse_junit(first))
    assert summ.outcomes_by_node(cases)["test_smoke.py::test_health"] == ["failed", "failed"]
