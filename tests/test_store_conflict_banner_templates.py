from __future__ import annotations

import re
from pathlib import Path

import pytest

_TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"


def _conflict_branch(name: str) -> str:
    text = (_TEMPLATES / name).read_text(encoding="utf-8")
    start = text.index("code === 'conflict_owner_name'")
    return text[start : start + 700]


@pytest.mark.parametrize("template", ["store_upload.html", "store_edit.html"])
def test_conflict_banner_shows_entity_status_and_hint(template):
    branch = _conflict_branch(template)
    for field in ("detail.name", "detail.entity_id", "detail.status", "detail.hint"):
        assert field in branch


@pytest.mark.parametrize("template", ["store_upload.html", "store_edit.html"])
def test_banner_text_is_assigned_as_text_not_html(template):
    text = (_TEMPLATES / template).read_text(encoding="utf-8")
    assert re.search(r"bannerText\.textContent\s*=\s*msg", text)
    assert not re.search(r"bannerText\.innerHTML", text)
