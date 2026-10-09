from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class TableGotcha(BaseModel):
    key: bool = False
    body: str


def normalize_gotchas(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [{"key": g.get("key") is True, "body": str(g["body"])} for g in raw if isinstance(g, dict) and g.get("body")]


def normalize_platforms(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [str(p) for p in raw if p not in (None, "")]
