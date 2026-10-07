"""The invite drawer's group step filters its list by a search box.

Runs the template's own `cdwFold` / `cdwGroupMatches` under node, so the test
proves which groups a query keeps, not that the functions exist in the source.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "admin_users.html"

_GROUPS = [
    {"name": "AI Team", "description": "Everyone who cares about Kai"},
    {"name": "Finance-team", "description": None},
    {"name": "Finance&KPIs dashboard readers", "description": "Live-data artifact readers"},
    {"name": "GroupOn", "description": "Externí: komentátoři sdílených artifactů"},
    {"name": "C-level", "description": "Confidential tables"},
]


def _extract_function(src: str, name: str) -> str:
    m = re.search(rf"^function {re.escape(name)}\(", src, re.MULTILINE)
    assert m, f"{name} declaration not found"
    j = src.index("{", m.start())
    depth = 0
    while True:
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[m.start() : j + 1]
        j += 1


def _matches(query: str) -> list[str]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    src = _TEMPLATE.read_text(encoding="utf-8")
    script = "\n".join(
        [
            _extract_function(src, "cdwFold"),
            _extract_function(src, "cdwGroupMatches"),
            f"const groups = {json.dumps(_GROUPS)};",
            f"const q = {json.dumps(query)};",
            "console.log(JSON.stringify(groups.filter(g => cdwGroupMatches(g, q)).map(g => g.name)));",
        ]
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_empty_query_keeps_every_group():
    assert _matches("") == [g["name"] for g in _GROUPS]
    assert _matches("   ") == [g["name"] for g in _GROUPS]


def test_matches_name_case_insensitively():
    assert _matches("finance") == ["Finance-team", "Finance&KPIs dashboard readers"]


def test_matches_description():
    assert _matches("confidential") == ["C-level"]


def test_every_term_must_match():
    assert _matches("finance readers") == ["Finance&KPIs dashboard readers"]


def test_ignores_diacritics_both_ways():
    assert _matches("sdilenych") == ["GroupOn"]
    assert _matches("Externi") == ["GroupOn"]


def test_group_without_description_does_not_match_null():
    assert _matches("null") == []


def test_no_match_returns_nothing():
    assert _matches("zzz") == []
