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
    "test_auth_guards.py::test_known_gamma": {"finding": "F-103"},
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


def test_summary_sections(junit_file: Path, known_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _run(
        ["--junit", str(junit_file), "--known", str(known_file), "--version", "1.4.0", "--run-url", "https://ci/1"],
        capsys,
    )
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "## RC regression: 1.4.0 · 3/9 passed"
    assert "**New failures (not in known issues): 2**" in lines
    assert any(line.startswith("- `test_smoke.py::test_health`: AssertionError: expected 200") for line in lines)
    assert any(line.startswith("- `test_route_sweep.py::test_routes`: failed on setup") for line in lines)
    assert "<details><summary><b>Known issues still failing: 2</b></summary>" in lines
    assert "- `test_auth_guards.py::test_known_alpha` → F-101" in lines
    assert "- `test_query_guards.py::test_known_beta` → F-102" in lines
    assert "**Known issues now passing (remove from list?): 1**" in lines
    assert "- `test_auth_guards.py::test_known_gamma` → F-103: fixed? remove from known_issues.yaml" in lines
    assert "**Skipped: 2**" in lines
    assert "- 2 × AGNES_RC_LLM is not 1" in lines
    assert "Run: https://ci/1" in lines
    assert lines[-1] == summ.DECISION_LINE
    assert out.index("New failures") < out.index("Known issues still failing") < out.index("now passing")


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


def test_known_key_without_params_covers_parametrized_case(tmp_path: Path) -> None:
    known = {"test_rbac_matrix.py::TestMatrix::test_cell": summ.KnownIssue(finding="C2-F1")}
    assert summ.match_known("test_rbac_matrix.py::TestMatrix::test_cell[analyst-t1-rest]", known) is not None
    assert summ.match_known("test_rbac_matrix.py::TestMatrix::test_other[x]", known) is None


def test_known_file_accepts_json(junit_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    known = tmp_path / "known.json"
    known.write_text(json.dumps(KNOWN), encoding="utf-8")
    code, out, _ = _run(["--junit", str(junit_file), "--known", str(known)], capsys)
    assert code == 0
    assert "**New failures (not in known issues): 2**" in out


def test_out_file_matches_stdout(junit_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out_file = tmp_path / "summary.md"
    code, out, _ = _run(["--junit", str(junit_file), "--out", str(out_file)], capsys)
    assert code == 0
    assert out_file.read_text(encoding="utf-8") == out


def test_summary_stays_within_sixty_lines(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cases = []
    for i in range(40):
        cases.append(
            f'<testcase classname="tests.remote.test_a" name="test_fail_{i}"><failure message="m{i}"/></testcase>'
        )
        cases.append(
            f'<testcase classname="tests.remote.test_b" name="test_x_{i}"><skipped type="pytest.xfail" message="k"/></testcase>'
        )
        cases.append(f'<testcase classname="tests.remote.test_c" name="test_p_{i}"/>')
        cases.append(
            f'<testcase classname="tests.remote.test_d" name="test_s_{i}"><skipped message="reason {i}"/></testcase>'
        )
    junit = tmp_path / "big.xml"
    junit.write_text(f"<testsuite>{''.join(cases)}</testsuite>", encoding="utf-8")
    known = tmp_path / "known.json"
    known.write_text(json.dumps({f"test_c.py::test_p_{i}": {"finding": f"F{i}"} for i in range(40)}), encoding="utf-8")
    code, out, _ = _run(["--junit", str(junit), "--known", str(known)], capsys)
    assert code == 0
    assert len(out.splitlines()) <= 60
    assert "- … and 32 more (see the junit artifact)" in out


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


def test_missing_junit_exits_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _run(["--junit", str(tmp_path / "missing.xml")], capsys)
    assert code == 2
    assert out == ""
    assert "unreadable (FileNotFoundError)" in err


def test_malformed_junit_exits_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    junit = tmp_path / "bad.xml"
    junit.write_text("<testsuite><testcase", encoding="utf-8")
    code, _, err = _run(["--junit", str(junit)], capsys)
    assert code == 2
    assert "not valid junit XML" in err


def test_wrong_root_exits_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    junit = tmp_path / "other.xml"
    junit.write_text("<html/>", encoding="utf-8")
    code, _, err = _run(["--junit", str(junit)], capsys)
    assert code == 2
    assert "expected <testsuites>" in err


def test_missing_known_file_exits_two(junit_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = _run(["--junit", str(junit_file), "--known", str(tmp_path / "nope.yaml")], capsys)
    assert code == 2
    assert "unreadable" in err


@pytest.mark.parametrize("content", ["- a\n- b\n", '"x.py::t": {"issue": ""}\n', "a: [\n"])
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
    assert [(case.node_id, label) for case, label in summary.known_failing] == [("test_sample.py::test_xfail", "F-102")]
    assert [(case.node_id, entry.finding) for case, entry in summary.known_passing] == [
        ("test_sample.py::test_xpass", "F-103")
    ]
    assert dict(summary.skipped) == {"flag off": 1}
