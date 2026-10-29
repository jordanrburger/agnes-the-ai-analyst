from __future__ import annotations

import unicodedata
from typing import Any


def fenced(field: str, value: Any) -> str:
    text = str(value or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f'<untrusted field="{field}">{text}</untrusted>'


def plain_text(value: Any, limit: int) -> str:
    text = "".join(ch if unicodedata.category(ch)[0] != "C" else " " for ch in str(value or ""))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
