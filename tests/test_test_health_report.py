from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from scripts.dev.test_health_report import (
    build_report,
    compare_coverage,
    mutation_section,
    seconds_section,
    summarize_runs,
)


def _git(repo: Path, *args: str, when: str = "2026-01-01T00:00:00Z") -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_AUTHOR_DATE": when,
        "GIT_COMMITTER_DATE": when,
    }
    return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True, text=True).stdout


def _tests(*names: str, prefix: str = "def") -> str:
    return "".join(f"{prefix} test_{name}():\n    assert True\n\n" for name in names)


def _merge_pr(repo: Path, number: int, day: int, files: dict[str, str]) -> None:
    when = f"2026-01-{day:02d}T00:00:00Z"
    _git(repo, "checkout", "-q", "-b", f"pr{number}", when=when)
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    _git(repo, "add", "-A", when=when)
    _git(repo, "commit", "-q", "-m", f"change {number}", when=when)
    _git(repo, "checkout", "-q", "main", when=when)
    _git(
        repo,
        "merge",
        "-q",
        "--no-ff",
        "-m",
        f"Merge pull request #{number} from org/pr{number}",
        f"pr{number}",
        when=when,
    )


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("repo")
    _git(root, "init", "-q", "-b", "main")
    (root / "tests").mkdir()
    (root / "tests/test_a.py").write_text(_tests("one", "two"))
    (root / ".test_durations").write_text(json.dumps({"a": 60, "b": 60}))
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    _merge_pr(root, 11, 5, {"tests/test_a.py": _tests("one", "three", "four") + _tests("five", prefix="async def")})
    _merge_pr(
        root,
        12,
        6,
        {
            "tests/test_b.py": _tests("b1", "b2", "b3", "b4"),
            "app/x.py": "a = 1\nb = 2\nc = 3\nd = 4\n",
            "tests/snapshots/s.txt": "x\n" * 10,
            "web/src/p.test.ts": "t\n" * 4,
        },
    )
    _merge_pr(
        root,
        13,
        7,
        {
            "connectors/jira/tests/test_c.py": _tests(*(f"c{i}" for i in range(10))),
            "src/helpers.py": _tests("not_a_test"),
            ".test_durations": json.dumps({"a": 60, "b": 60, "c": 180}),
            "tests/test_value_ratchet_frozen.json": json.dumps(
                {"no_assertion": {"tests/test_a.py": 2, "tests/test_b.py": 1}}
            ),
        },
    )
    return root


def _root_commit(repo: Path) -> str:
    return _git(repo, "rev-list", "--max-parents=0", "HEAD").strip()


@pytest.mark.parametrize("since", ["root", "2026-01-02"])
def test_window_aggregates(repo: Path, since: str) -> None:
    report = build_report(repo, _root_commit(repo) if since == "root" else since, "HEAD")

    assert report["window"]["start_rev"] == _root_commit(repo)
    assert [(pr["pr"], pr["tests_added"], pr["tests_removed"], pr["new_test_files"]) for pr in report["prs"]] == [
        (11, 3, 1, []),
        (12, 4, 0, ["tests/test_b.py"]),
        (13, 10, 0, ["connectors/jira/tests/test_c.py"]),
    ]
    summary = report["summary"]
    assert (summary["pr_count"], summary["tests_added"], summary["tests_removed"]) == (3, 17, 1)
    assert (summary["median_added"], summary["p90_added"], summary["new_file_pr_share"]) == (4, 10, 0.6667)
    assert [pr["pr"] for pr in summary["top_added"]] == [13, 12, 11]
    assert [(pr["test_lines"], pr["production_lines"], pr["test_share"]) for pr in report["prs"]] == [
        (7, 0, 1.0),
        (16, 4, 0.8),
        (31, 3, 0.9118),
    ]
    assert (summary["median_test_share"], summary["test_share_prs"]) == (0.9118, 3)
    assert report["durations"] == {
        "start": {"cpu_minutes": 2.0, "tests": 2},
        "end": {"cpu_minutes": 5.0, "tests": 3},
        "delta": {"cpu_minutes": 3.0, "tests": 1},
    }
    assert report["ratchet"] == {"start": None, "end": {"no_assertion": 3}}
    assert report["notes"] == []
    assert report["ci"] is None


def test_window_without_merges_or_ratchet(repo: Path) -> None:
    report = build_report(repo, _root_commit(repo), _root_commit(repo))

    assert report["summary"] == {
        "pr_count": 0,
        "tests_added": 0,
        "tests_removed": 0,
        "median_added": None,
        "p90_added": None,
        "new_file_pr_share": None,
        "median_test_share": None,
        "test_share_prs": 0,
        "top_added": [],
    }
    assert report["durations"]["delta"] == {"cpu_minutes": 0.0, "tests": 0}
    assert report["ratchet"] is None
    assert report["notes"] == ["tests/test_value_ratchet_frozen.json exists at neither end of the window"]


def test_failure_share_counts_only_success_and_failure() -> None:
    assert summarize_runs(["success", "failure", "success", "cancelled", "success", "skipped", "cancelled", ""]) == {
        "workflow": ".github/workflows/ci.yml",
        "runs": 8,
        "success": 3,
        "failure": 1,
        "other_conclusions": {"cancelled": 2, "skipped": 1},
        "in_progress": 1,
        "failure_share": 0.25,
    }


def _coverage(run_id: int, covered: dict[str, bool]) -> dict:
    features = [{"name": name, "area": name.split(":")[0], "covered": value} for name, value in covered.items()]
    hits = sum(covered.values())
    return {
        "run_id": run_id,
        "commit": "abc",
        "created_at": f"2026-01-0{run_id}T00:00:00Z",
        "summary": {"features": len(features), "covered": hits, "share": round(hits / len(features), 4)},
        "features": features,
    }


def test_coverage_change_since_last_week() -> None:
    latest = _coverage(8, {"api: a": True, "api: b": False, "cli: agnes c": True, "job: d": False})
    previous = _coverage(1, {"api: a": True, "api: b": True, "cli: agnes c": False})

    section = compare_coverage(latest, previous)

    assert (section["covered"], section["features"], section["share"], section["share_change"]) == (2, 4, 0.5, -0.1667)
    assert section["uncovered"] == {"api": ["api: b"], "job": ["job: d"]}
    assert (section["newly_covered"], section["lost_coverage"], section["new_uncovered"]) == (
        ["cli: agnes c"],
        ["api: b"],
        ["job: d"],
    )
    assert compare_coverage(latest, None)["previous"] is None


def test_mutation_overview_skips_without_the_probe(tmp_path: Path) -> None:
    assert mutation_section(tmp_path) == (
        None,
        ["mutation overview skipped: scripts/dev/mutation_probe.py is not on this branch"],
    )


def test_seconds_by_kind_and_expensive_set_scaled_to_baseline_hardware() -> None:
    baseline = {"tests/test_x.py::test_a": 10.0, "tests/test_y.py::test_b": 1.0, "tests/test_y.py::test_c": 2.0}
    durations = {
        "tests/test_x.py::test_a[one]": 12.0,
        "tests/test_x.py::test_a[two]": 12.0,
        "tests/test_y.py::test_b": 2.0,
        "tests/test_y.py::test_c": 4.0,
    }
    kinds = {"subprocess_call": {"tests/test_x.py": ("tests/test_x.py::test_a", "tests/test_x.py::test_gone")}}
    expensive = {"baseline_rev": "abc", "files": ["tests/test_x.py", "tests/test_renamed.py"]}

    section = seconds_section(durations, kinds, expensive, baseline)

    assert section["by_kind"] == {"subprocess_call": {"tests": 2, "measured": 1, "seconds": 24.0}}
    assert section["expensive_set"] == {
        "files": 2,
        "unmeasured_files": ["tests/test_renamed.py"],
        "seconds": 24.0,
        "baseline_rev": "abc",
        "baseline_seconds": 10.0,
        "hardware_scale": 2.0,
        "compared_tests": 2,
        "remeasured_tests": 2,
        "scaled_seconds": 12.0,
        "delta_seconds": 2.0,
    }
