from __future__ import annotations

from app.api.design_systems import search_rows

ROWS = [
    {"id": "a", "name": "Příliš Žlutý Report", "slug": "zluty-report"},
    {"id": "b", "name": "Board Presentation", "slug": "board-deck"},
    {"id": "c", "name": "Report Board", "slug": "r2"},
]


def test_search_ignores_accents_and_case_and_needs_every_term():
    assert [r["id"] for r in search_rows(ROWS, "prilis zluty")] == ["a"]
    assert [r["id"] for r in search_rows(ROWS, "REPORT board")] == ["c"]
    assert [r["id"] for r in search_rows(ROWS, "board deck")] == ["b"]
    assert search_rows(ROWS, "report nothing") == []
