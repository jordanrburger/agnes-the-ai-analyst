from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from src.corporate_memory.retarget import RETARGETED, RETARGETED_TO_KEY
from src.corporate_memory.scope import MemoryReader
from src.repositories import memory_items_repo
from src.repositories.improvement_proposals_pg import STATUS_APPLIED

_RETARGET_NOTE = re.compile(r"retargeted to memory as (\S+)")


def decision_effects_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("memory_decision_effects"))


def retired_item_ids(row: Mapping[str, Any]) -> list[str]:
    payload = row.get("payload") or {}
    target = str(row.get("target_id") or "")
    if row.get("action") == "retire":
        return [target] if target else []
    if row.get("action") == "resolve_conflict":
        return list(dict.fromkeys(str(i) for i in payload.get("conflict_item_ids") or [] if str(i) != target))
    return []


def moved_to(row: Mapping[str, Any]) -> str | None:
    if row.get("policy_decision") != RETARGETED:
        return None
    payload = row.get("payload") or {}
    if payload.get(RETARGETED_TO_KEY):
        return str(payload[RETARGETED_TO_KEY])
    found = _RETARGET_NOTE.search(str(row.get("decision_note") or ""))
    return found.group(1) if found else None


def _result(row: Mapping[str, Any], revisions: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    if row.get("status") != STATUS_APPLIED or row.get("target_kind") != "memory":
        return None
    revision = revisions.get(str(row["id"]))
    if revision is not None:
        return {"item_id": revision["item_id"], "revision": revision["revision"]}
    if row.get("action") == "retire" and row.get("target_id"):
        return {"item_id": str(row["target_id"]), "revision": None}
    return None


def _retired(
    proposal_id: str, item_id: str, item: Mapping[str, Any] | None, sees: Callable[[Sequence[str]], bool]
) -> dict[str, Any]:
    visible = item is not None and sees(list(item.get("domain_ids") or []))
    return {
        "id": item_id if visible else None,
        "title": str(item["title"]) if visible and item is not None else None,
        "active": item is not None and item.get("status") == "active",
        "retired_by_this": item is not None and _retired_by(item, proposal_id),
    }


def _retired_by(item: Mapping[str, Any], proposal_id: str) -> bool:
    if item.get("status") == "active":
        return False
    recorded = item.get("retired_by_proposal_id")
    if recorded is None and item.get("retired_by") is None:
        return True
    return recorded == proposal_id


def decision_effects(
    rows: Sequence[Mapping[str, Any]], *, sees: Callable[[Sequence[str]], bool], may_follow_move: bool
) -> dict[str, dict[str, Any]]:
    relevant = [r for r in rows if r.get("target_kind") == "memory" or r.get("policy_decision") == RETARGETED]
    if not relevant:
        return {}
    reader = MemoryReader.organisation()
    repo = memory_items_repo()
    items = repo.current_many([i for r in relevant for i in retired_item_ids(r)], reader=reader)
    revisions = repo.revisions_from_proposals(
        [str(r["id"]) for r in relevant if r.get("status") == STATUS_APPLIED], reader=reader
    )
    out: dict[str, dict[str, Any]] = {}
    for row in relevant:
        moved = moved_to(row)
        out[str(row["id"])] = {
            "retires": [_retired(str(row["id"]), i, items.get(i), sees) for i in retired_item_ids(row)],
            "reason": (row.get("payload") or {}).get("reason") if row.get("action") == "retire" else None,
            "result": _result(row, revisions),
            "moved_to_memory": moved is not None,
            "moved_to": moved if may_follow_move else None,
        }
    return out
