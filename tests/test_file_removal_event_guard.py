from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCANNED = ("app", "src", "connectors", "services", "cli")
PURGE = "_purge_file_row"
RECORD = "_record_corpus_file_event"


def _called_names(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for call in ast.walk(node):
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        if isinstance(func, ast.Name):
            names.add(func.id)
        elif isinstance(func, ast.Attribute):
            names.add(func.attr)
    return names


def _purging_functions() -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    found = []
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob("*.py")):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name == PURGE:
                    continue
                if PURGE in _called_names(node):
                    found.append((f"{path.relative_to(ROOT)}::{node.name}", node))
    return found


def test_the_guard_finds_the_known_removal_paths() -> None:
    names = {name for name, _ in _purging_functions()}
    assert "app/api/collections.py::delete_file" in names
    assert "app/api/collections.py::_purge_file_row_with_event" in names


@pytest.mark.parametrize("name,node", _purging_functions(), ids=lambda v: v if isinstance(v, str) else "")
def test_every_file_removal_records_a_deleted_event(name: str, node: ast.AST) -> None:
    assert RECORD in _called_names(node), (
        f"{name} removes a file with {PURGE} but records no event; call {PURGE}_with_event instead, "
        f"or {RECORD}(change='deleted', ...) after the purge, so the removal shows in the changes feed "
        "(docs/api-reference.md, GET …/changes)"
    )
