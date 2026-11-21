from __future__ import annotations

from functools import cache
from pathlib import Path

_RAILS_FILE = Path(__file__).with_name("views_rails.md")


@cache
def _views_text() -> str:
    return _RAILS_FILE.read_text(encoding="utf-8")


def views_rails() -> str:
    from app.switches import switch_value

    if not switch_value("chat_views"):
        return ""
    return "\n\n---\n\n" + _views_text()
