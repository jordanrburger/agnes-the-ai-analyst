from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from src.corporate_memory.delivery import audience_for, delivery_enabled, select_items
from src.corporate_memory.retrieval import SAME_LESSON_LEXICAL, lexical_score
from src.corporate_memory.scope import KIND_USER, Scope


def _own_pending(row: Mapping[str, Any], user_id: str) -> bool:
    try:
        scope = Scope.parse(str(row.get("scope") or ""))
    except ValueError:
        return False
    return row.get("status") == "pending" and scope.kind == KIND_USER and scope.user_id == user_id


def organization_statements_for(rows: Sequence[Mapping[str, Any]], user: Mapping[str, Any]) -> dict[str, dict]:
    user_id = str(user.get("id") or "")
    pending = [row for row in rows if _own_pending(row, user_id)]
    if not pending or not delivery_enabled():
        return {}
    items = [item for item in select_items(audience_for(dict(user))) if item.get("statement")]
    found: dict[str, dict] = {}
    for row in pending:
        best: tuple[float, Mapping[str, Any]] | None = None
        for item in items:
            score = lexical_score(str(row.get("content") or ""), str(item["statement"]))
            if score >= SAME_LESSON_LEXICAL and (best is None or score > best[0]):
                best = (score, item)
        if best is not None:
            found[str(row["id"])] = {"item_id": str(best[1]["id"]), "statement": str(best[1]["statement"])}
    return found
