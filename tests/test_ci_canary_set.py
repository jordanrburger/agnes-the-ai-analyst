from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from scripts.ci.canary_set import build, leave_one_week_out, sweep_files

RULES = {"enumerates": [r"\bapp\.routes\b"], "whole_surface_name": "guard|sweep"}


def incident(name: str, week: str, *files: str, flaky: bool = False) -> dict[str, Any]:
    return {
        "incident_id": name,
        "week": week,
        "flaky": flaky,
        "mass": False,
        "requeue_of": "",
        "flaky_reasons": {},
        "failing_tests": [f"{path}::test_it" for path in files],
        "full_suite_only": True,
    }


def repo_with(tmp_path: Path, files: dict[str, str]) -> set[str]:
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return set(files)


def test_a_sweep_is_a_guard_named_file_that_enumerates_the_surface(tmp_path: Path) -> None:
    existing = repo_with(
        tmp_path,
        {
            "tests/test_route_guard.py": "for r in app.routes: pass",
            "tests/test_route_unit.py": "for r in app.routes: pass",
            "tests/test_other_guard.py": "assert 1",
        },
    )

    assert sweep_files(tmp_path, sorted(existing), RULES) == ["tests/test_route_guard.py"]


def test_the_set_covers_the_most_incidents_per_second_inside_the_budget(tmp_path: Path) -> None:
    existing = repo_with(tmp_path, {path: "" for path in ("tests/a.py", "tests/b.py", "tests/c.py", "tests/d.py")})
    durations = {"tests/a.py::t": 40.0, "tests/b.py::t": 5.0, "tests/c.py::t": 5.0, "tests/d.py::t": 50.0}
    incidents = [
        incident("1", "w1", "tests/a.py"),
        incident("2", "w1", "tests/a.py", "tests/b.py"),
        incident("3", "w1", "tests/c.py"),
        incident("4", "w1", "tests/d.py"),
        incident("5", "w1", "tests/d.py", flaky=True),
    ]

    chosen = build(incidents, durations, existing, RULES, 0.1, tmp_path)

    assert chosen["learned"] == ["tests/b.py", "tests/c.py"]
    assert chosen["share"] == pytest.approx(0.1)


def test_recall_is_measured_on_a_week_the_set_was_not_built_from(tmp_path: Path) -> None:
    existing = repo_with(tmp_path, {path: "" for path in ("tests/a.py", "tests/b.py", "tests/c.py")})
    durations = {"tests/a.py::t": 1.0, "tests/b.py::t": 1.0, "tests/c.py::t": 100.0}
    incidents = [
        incident("1", "w1", "tests/a.py"),
        incident("2", "w2", "tests/a.py"),
        incident("3", "w3", "tests/b.py"),
        incident("4", "w3", "tests/c.py"),
    ]

    report = leave_one_week_out(incidents, durations, existing, RULES, 0.05, tmp_path)

    assert [(row["week"], row["caught"], row["held_out_incidents"]) for row in report["weeks"]] == [
        ("w1", 1, 1),
        ("w2", 1, 1),
        ("w3", 0, 2),
    ]
    assert report["recall"] == pytest.approx(0.5)


def test_a_sweep_without_a_recorded_duration_is_priced_at_the_median_and_still_forced(tmp_path: Path) -> None:
    existing = repo_with(
        tmp_path,
        {"tests/a.py": "", "tests/b.py": "", "tests/c.py": "", "tests/test_new_guard.py": "for r in app.routes: pass"},
    )
    durations = {"tests/a.py::t": 1.0, "tests/b.py::t": 2.0, "tests/c.py::t": 3.0, "tests/gone.py::t": 1000.0}

    chosen = build([], durations, existing, RULES, 0.5, tmp_path)

    assert chosen["forced"] == ["tests/test_new_guard.py"]
    assert chosen["seconds"] == pytest.approx(2.0)
    assert chosen["share"] == pytest.approx(0.25)
