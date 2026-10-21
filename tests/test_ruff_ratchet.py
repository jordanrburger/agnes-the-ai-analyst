from __future__ import annotations

import json

import pytest

from scripts.ci.ruff_ratchet import (
    RatchetError,
    Violation,
    changed_python_files,
    locked_ruff_version,
    parse_violations,
    regressions,
)


def _violation(code: str, row: int) -> Violation:
    return Violation(code=code, row=row, column=1, message=code)


def test_a_rule_that_gains_a_violation_fails_while_moved_or_removed_ones_pass():
    before = [_violation("BLE001", 10), _violation("F401", 1)]
    moved = [_violation("BLE001", 40), _violation("F401", 1)]
    assert regressions("app/x.py", before, moved) == []
    assert regressions("app/x.py", before, [_violation("BLE001", 40)]) == []

    grown = [*moved, _violation("BLE001", 90)]
    [found] = regressions("app/x.py", before, grown)
    assert (found.code, found.before, found.after) == ("BLE001", 1, 2)
    assert [v.row for v in found.violations] == [40, 90]


def test_renames_compare_against_the_old_path_and_new_or_deleted_files_have_no_base():
    name_status = (
        "M\tapp/kept.py\n"
        "R091\tapp/old.py\tapp/new.py\n"
        "C075\tapp/src.py\tapp/copy.py\n"
        "A\tapp/added.py\n"
        "D\tapp/gone.py\n"
        "R100\tnotes/example.txt\tnotes/example.py\n"
        "M\tREADME.md\n"
    )
    assert [(f.path, f.base_path) for f in changed_python_files(name_status)] == [
        ("app/kept.py", "app/kept.py"),
        ("app/new.py", "app/old.py"),
        ("app/copy.py", None),
        ("app/added.py", None),
        ("notes/example.py", None),
    ]


def test_syntax_errors_count_as_a_rule_and_the_locked_version_is_required():
    payload = json.dumps(
        [
            {"code": None, "location": {"row": 2, "column": 7}, "message": "Expected a parameter"},
            {"code": "F401", "location": {"row": 1, "column": 8}, "message": "`os` imported but unused"},
        ]
    )
    assert [v.code for v in parse_violations(payload)] == ["invalid-syntax", "F401"]

    lock = 'version = 1\n\n[[package]]\nname = "ruff"\nversion = "0.16.8"\nsource = { registry = "x" }\n'
    assert locked_ruff_version(lock) == "0.16.8"
    with pytest.raises(RatchetError):
        locked_ruff_version('[[package]]\nname = "ruff-lsp"\nversion = "1.0"\n')
