from __future__ import annotations
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TABLES = ROOT / "app" / "web" / "templates" / "admin_tables.html"


def _extract(source: str, signature: str) -> str:
    start = source.index(signature)
    depth = 0
    started = False
    for i in range(start, len(source)):
        if source[i] == "{":
            depth += 1
            started = True
        elif source[i] == "}":
            depth -= 1
            if started and depth == 0:
                return source[start : i + 1]
    raise AssertionError(signature)


@pytest.mark.parametrize(
    "anchor",
    [
        "function saveBqTabEdit(",
        "if (t.closest('#bulkDelete')) {",
        "function deleteTable(",
    ],
)
def test_every_table_write_that_can_widen_goes_through_the_widen_confirmation(anchor):
    html = TABLES.read_text(encoding="utf-8")
    body = _extract(html, anchor)
    assert "sendWithWidenConfirm('/api/admin/registry/'" in body
    assert "fetch('/api/admin/registry/'" not in body
