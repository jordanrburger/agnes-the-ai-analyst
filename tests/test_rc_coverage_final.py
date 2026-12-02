from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

SCRIPTS = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "agnes-rc-regression" / "scripts"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"rc_{name}", SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _final(run: Path) -> dict[str, tuple[str, str]]:
    with (run / "triage" / "coverage_final.csv").open() as handle:
        return {r["id"]: (r["status"], r["by"]) for r in csv.DictReader(handle)}


def _run(run: Path, *extra: str) -> None:
    module = _load("coverage_final")
    saved = sys.argv
    sys.argv = ["coverage_final.py", "--run-dir", str(run), *extra]
    try:
        module.main()
    finally:
        sys.argv = saved


def test_rows_file_marks_unrecorded_rows_not_reached(tmp_path: Path) -> None:
    (tmp_path / "D1").mkdir()
    (tmp_path / "D1" / "checklist.md").write_text(
        "D1-1 #10 | pass | cmp | ev\nD1-1-on #10 | fail | x\nD1-2 #11 | blocked: flag-off: off | x\n"
        "D1-3 #12 | deferred: time |\nD1-9 #13 | fail | x\n"
    )
    (tmp_path / "D1" / "coverage_status.csv").unlink(missing_ok=True)
    rows = tmp_path / "rows.txt"
    rows.write_text("# D1 heading\nEach row: verify the part.\n\nD1-1 #10A\nD1-2\nD1-3\nD1-4\nD1-5\n")
    _run(tmp_path, "--rows-file", str(rows))
    final = _final(tmp_path)
    assert final["D1-1"] == ("pass", "D1")
    assert final["D1-2"][0] == "blocked: flag-off: off"
    assert final["D1-3"][0] == "deferred: time"
    assert "Each" not in final
    assert final["D1-4"][0] == "not-reached"
    assert final["D1-5"][0] == "not-reached"
    assert final["D1-9"][0] == "fail"


def test_without_rows_file_unrecorded_inventory_row_stays_missing(tmp_path: Path) -> None:
    (tmp_path / "coverage").mkdir()
    (tmp_path / "coverage" / "coverage.csv").write_text("id,surface,item,owner,source,note\nA,x,x,C2,x,\nB,x,x,C3,x,\n")
    (tmp_path / "C2").mkdir()
    (tmp_path / "C2" / "coverage_status.csv").write_text("id,status,note\nA,pass,\n")
    _run(tmp_path)
    assert _final(tmp_path) == {"A": ("pass", "C2"), "B": ("missing", "")}


def test_owner_rules_export_matches_the_rules_the_inventory_applies() -> None:
    inventory = _load("build_inventory")
    rules = json.loads(json.dumps(inventory.owner_rules()))
    assert rules["api"]["unmatched_post"]["unless_path_ends_with"] == "}"
    assert rules["api"]["rules"][0] == {"pattern": inventory.API_OWNERS[0][0], "owner": "C3"}
    assert rules["cli"]["first_word"]["auth"] == "C3"
    assert rules["cli"]["first_word"]["query"] == "C6"
    assert rules["fallback"] == "C8"
