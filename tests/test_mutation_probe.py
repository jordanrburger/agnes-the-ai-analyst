from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.dev.mutation_probe import LineMap, Mutant, build_report, main, mutants_for_line, write_outputs

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "dev" / "mutation_probe.py"

AGES_COMMITTED = """\
def is_adult(age):
    adult = age >= 18
    return adult


def unused(flag):
    return not flag
"""

AGES_WORKING = """\
def is_adult(age):
    adult = age >= 18
    return adult


def is_senior(age):
    senior = age >= 65
    return senior


def unused(flag):
    return not flag
"""

STRONG_TEST = """\
from src.ages import is_adult


def test_boundary():
    assert is_adult(18) is True
    assert is_adult(17) is False
"""

WEAK_TEST = """\
from src.ages import is_senior


def test_senior_runs():
    assert isinstance(is_senior(70), bool)
"""


@pytest.mark.parametrize(
    ("body", "operator", "expected"),
    [
        pytest.param("    ok = a >= b", "compare_flip", "    ok = a < b", id="compare_flip"),
        pytest.param("    ok = a not in b", "compare_flip", "    ok = a in b", id="compare_flip_not_in"),
        pytest.param("    ok = a and b", "boolop_swap", "    ok = a or b", id="boolop_swap"),
        pytest.param("    ok = True", "bool_flip", "    ok = False", id="bool_flip"),
        pytest.param("    ok = not a", "not_removed", "    ok = a", id="not_removed"),
        pytest.param("    return a", "return_none", "    return None", id="return_none"),
        pytest.param("    total = a + b", "arith_swap", "    total = a - b", id="arith_swap"),
        pytest.param('    label = "č" + a', "arith_swap", '    label = "č" - a', id="arith_swap_after_utf8"),
    ],
)
def test_mutant_generator_rewrites_exactly_the_operator(body: str, operator: str, expected: str) -> None:
    source = f"def f(a, b):\n{body}\n"
    mutated = [line for op, _, _, line in mutants_for_line(source, 2) if op == operator]
    assert mutated == [expected]


def test_github_output_annotates_each_survivor_on_its_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    survivor = Mutant(
        "src/quota.py", 7, "compare_flip", 11, "    full = used % 100 >= cap", "    full = used % 100 < cap"
    )
    survivor.covering, survivor.status = ["tests/test_quota.py::test_cap"], "survived"
    killed = Mutant("src/quota.py", 9, "return_none", 4, "    return full", "    return None", status="killed")
    report = build_report(
        "diff",
        "origin/main",
        {"src/quota.py": {7, 9, 12}},
        [],
        "",
        [survivor, killed],
        2,
        {"src/quota.py": [12]},
        LineMap(),
    )

    write_outputs(report, None, True)

    assert capsys.readouterr().out.splitlines()[-1] == (
        "::warning file=src/quota.py,line=7,title=Surviving mutant::compare_flip: full = used %25 100 >= cap -> "
        "full = used %25 100 < cap (1 covering tests). Kill it with an assertion or argue it is equivalent in the PR "
        "description."
    )
    assert summary.read_text().splitlines()[2:] == [
        "Score **50%**: 1 killed, 1 survived, 0 excluded (2 mutants on 2 mutable covered lines).",
        "",
        "Uncovered changed lines: 1.",
        "",
        "| File | Line | Operator | Original | Mutated | Covering tests |",
        "| --- | --- | --- | --- | --- | --- |",
        "| `src/quota.py` | 7 | compare_flip | `full = used % 100 >= cap` | `full = used % 100 < cap` | 1 |",
    ]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_probe_fails_loudly_when_the_selector_refuses_the_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    (tmp_path / "src").mkdir()
    magnet = tmp_path / "src" / "db.py"
    magnet.write_text("def schema():\n    return 1\n")
    _git(tmp_path, "init", "--quiet")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "user.name=probe", "-c", "user.email=probe@example.com", "commit", "--quiet", "-m", "init")
    magnet.write_text("def schema():\n    return 2\n")

    code = main(["--base", "HEAD", "--repo", str(tmp_path)])

    assert code == 2
    assert "the impacted selector refused: src/db.py is a merge magnet" in capsys.readouterr().err


def test_probe_reports_the_mutant_only_a_weak_test_misses(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir()
    ages = repo / "src" / "ages.py"
    (repo / "src" / "__init__.py").write_text("")
    ages.write_text(AGES_COMMITTED)
    (repo / "tests" / "test_ages.py").write_text(STRONG_TEST)
    _git(repo, "init", "--quiet")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=probe", "-c", "user.email=probe@example.com", "commit", "--quiet", "-m", "init")
    ages.write_text(AGES_WORKING)
    (repo / "tests" / "test_senior.py").write_text(WEAK_TEST)
    before = ages.read_bytes()
    report_path = tmp_path / "report.json"

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--paths", "src/ages.py", "--tests", "tests"]
        + ["--workers", "2", "--json", str(report_path)],
        cwd=repo,
        env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    report = json.loads(report_path.read_text())
    outcomes = {(m["line"], m["operator"], m["status"]) for m in report["mutants"]}
    assert outcomes == {
        (2, "compare_flip", "killed"),
        (3, "return_none", "killed"),
        (7, "compare_flip", "survived"),
        (8, "return_none", "killed"),
    }
    assert [(s["line"], s["mutated"], s["covering"]) for s in report["survivors"]] == [
        (7, "    senior = age < 65", ["tests/test_senior.py::test_senior_runs"])
    ]
    assert report["score"] == 0.75
    assert report["uncovered_lines"] == {"src/ages.py": [12]}
    assert result.stdout.splitlines()[1:4] == [
        "Survivors (kill each with an assertion, or argue it is equivalent):",
        "  src/ages.py:7 compare_flip (1 covering tests)",
        "    - senior = age >= 65",
    ]
    assert ages.read_bytes() == before
    worktrees = subprocess.run(
        ["git", "-C", str(repo), "worktree", "list"], capture_output=True, text=True, check=True
    ).stdout
    assert len(worktrees.splitlines()) == 1
