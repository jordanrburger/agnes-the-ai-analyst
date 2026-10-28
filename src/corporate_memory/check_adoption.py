from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from collections.abc import Mapping
from typing import Any

from sqlalchemy.engine import Connection

from src.corporate_memory.check_scoring import ARM_CANDIDATE, STATUS_VERIFIED
from src.repositories import memory_checks_repo


def _losers(proposal: Mapping[str, Any]) -> list[str]:
    target = proposal.get("target_id")
    conflict_ids = (proposal.get("payload") or {}).get("conflict_item_ids") or []
    return list(dict.fromkeys(i for i in conflict_ids if i != target))


def _still_guarding(proposal: Mapping[str, Any], target: str | None) -> list[str]:
    if not target or "statement" in ((proposal.get("payload") or {}).get("edited_fields") or []):
        return []
    evaluation = memory_checks_repo().latest_evaluation(proposal["id"], reader=MemoryReader.organisation())
    if evaluation is None or evaluation.get("status") != STATUS_VERIFIED:
        return []
    ran = set(evaluation.get("regression_check_ids") or [])
    held = {
        run["check_id"]
        for run in memory_checks_repo().runs_for_evaluation(evaluation["id"], reader=MemoryReader.organisation())
        if run["check_id"] in ran and run["arm"] == ARM_CANDIDATE and run.get("verdict") == "pass"
    }
    targets = memory_checks_repo().list_checks(item_id=target, reader=MemoryReader.organisation())
    return [check["id"] for check in targets if check["id"] in held]


def adopt_checks(
    conn: Connection, *, proposal: Mapping[str, Any], item: Mapping[str, Any] | None, decision: str
) -> None:
    checks = memory_checks_repo()
    proposal_id = proposal["id"]
    action = proposal["action"]
    target = proposal.get("target_id")
    if decision == "reject" or item is None:
        checks.retire_checks(proposal_id=proposal_id, conn=conn)
        return
    if action == "create":
        checks.adopt_for_item(proposal_id=proposal_id, item_id=item["id"], supersede_existing=False, conn=conn)
    elif action in ("update", "resolve_conflict"):
        replaces = bool(checks.list_checks(proposal_id=proposal_id, limit=1, reader=MemoryReader.organisation()))
        checks.adopt_for_item(
            proposal_id=proposal_id,
            item_id=item["id"],
            supersede_existing=replaces,
            keep=_still_guarding(proposal, target) if replaces else (),
            conn=conn,
        )
        if action == "resolve_conflict":
            for loser in _losers(proposal):
                checks.retire_checks(item_id=loser, conn=conn)
    elif action == "retire":
        checks.retire_checks(item_id=target, conn=conn)
        checks.retire_checks(proposal_id=proposal_id, conn=conn)
