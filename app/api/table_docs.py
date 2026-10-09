"""Per-table documentation fields shared by the catalog and data-package detail responses.

Both the table detail (``/api/catalog/tables/{id}``) and a data package's table list
(``/api/data-packages/{slug}/detail``) return a table's gotchas and platforms. They read
the same stored JSON, so they normalise it the same way: a gotcha that is not an object
with a body is dropped, and a platform is always a string.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class TableGotcha(BaseModel):
    key: bool = False
    body: str


def normalize_gotchas(raw: Any) -> list[dict[str, Any]]:
    """Stored gotchas as ``{key, body}`` dicts, skipping anything without a body."""
    if not isinstance(raw, list):
        return []
    return [{"key": g.get("key") is True, "body": str(g["body"])} for g in raw if isinstance(g, dict) and g.get("body")]


def normalize_platforms(raw: Any) -> list[str]:
    """Stored platforms as strings, skipping empty values."""
    if not isinstance(raw, list):
        return []
    return [str(p) for p in raw if p not in (None, "")]
