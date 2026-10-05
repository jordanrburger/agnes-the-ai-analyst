from __future__ import annotations

import ast
from pathlib import Path

import pytest

SHAREPOINT_DIR = Path(__file__).resolve().parents[1] / "connectors" / "sharepoint"
SPLITTERS = {"split", "rsplit", "partition", "rpartition"}


def _sources() -> list[Path]:
    return sorted(SHAREPOINT_DIR.glob("*.py"))


def _display_path_splits(path: Path) -> list[int]:
    tree = ast.parse(path.read_text())
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in SPLITTERS:
            continue
        operands = [node.func.value, *node.args]
        if any("display_path" in ast.dump(operand) for operand in operands):
            lines.append(node.lineno)
    return lines


@pytest.mark.parametrize("path", _sources(), ids=lambda p: p.name)
def test_no_code_derives_a_drive_path_by_splitting_display_path(path: Path) -> None:
    assert _display_path_splits(path) == [], (
        f"{path.name} splits display_path; a folder scope's drive-relative root comes from Graph "
        "(crawler._scope_rel_root / graph_client.get_item_rel_path), never from the label"
    )


def test_the_display_path_parser_is_gone() -> None:
    from connectors.sharepoint import acl_sync

    assert not hasattr(acl_sync, "scope_rel_root")
