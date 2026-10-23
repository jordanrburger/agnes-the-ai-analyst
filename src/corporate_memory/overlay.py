from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from src.corporate_memory.candidates import candidate_item_id
from src.corporate_memory.payload import merged_payload

if TYPE_CHECKING:
    from src.corporate_memory.delivery import DeliveryAudience

MEMORY_TARGET = "memory"
EARLIEST = datetime.min.replace(tzinfo=UTC)


class OverlayError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CandidateOverlay:
    proposal_ids: tuple[str, ...]
    replace: Mapping[str, dict] = field(default_factory=dict)
    add: tuple[dict, ...] = ()
    remove: frozenset[str] = frozenset()
    support: Mapping[str, int] = field(default_factory=dict)

    def row_ids(self) -> frozenset[str]:
        return frozenset(self.replace) | {str(row["id"]) for row in self.add}

    def fingerprint(self) -> str:
        body = {
            "proposals": list(self.proposal_ids),
            "replace": {
                k: [v["revision"], v["statement"], v["scope"], v["domain_ids"]]
                for k, v in sorted(self.replace.items())
            },
            "add": [[r["id"], r["statement"], r["scope"], r["domain_ids"]] for r in self.add],
            "remove": sorted(self.remove),
        }
        return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


@dataclass(frozen=True)
class CheckDelivery:
    session_id: str
    arm: str
    audience: DeliveryAudience
    overlay: CandidateOverlay | None
    skill_fingerprint: str | None = None

    def overlay_fingerprint(self) -> str | None:
        return self.overlay.fingerprint() if self.overlay else self.skill_fingerprint


def _row(item_id: str, revision: int, payload: dict, proposal: Mapping, updated_at: Any) -> dict:
    return {
        "id": item_id,
        "status": "active",
        "revision": revision,
        "title": payload["title"] or str(proposal.get("subject") or ""),
        "statement": payload["statement"],
        "entities": payload["entities"],
        "scope": payload["scope"],
        "domain_ids": payload["domain_ids"],
        "updated_at": updated_at,
        "proposal_id": proposal["id"],
    }


def _active(current: Mapping[str, Mapping], item_id: Any) -> Mapping:
    row = current.get(str(item_id or ""))
    if row is None or row.get("status") != "active":
        raise OverlayError("target_not_active")
    return row


def build_overlay(proposals: Sequence[Mapping], current: Mapping[str, Mapping]) -> CandidateOverlay:
    replace: dict[str, dict] = {}
    add: list[dict] = []
    remove: set[str] = set()
    support: dict[str, int] = {}
    touched: set[str] = set()
    for proposal in proposals:
        if (proposal.get("target_kind") or MEMORY_TARGET) != MEMORY_TARGET:
            raise OverlayError("not_a_memory_proposal")
        payload = merged_payload(dict(proposal.get("payload") or {}), None)
        action = proposal["action"]
        users = int(proposal.get("support_distinct_users") or 0)
        stamp = proposal.get("created_at") or EARLIEST
        if action == "create":
            row = _row(candidate_item_id(proposal["id"]), 1, payload, proposal, stamp)
            add.append(row)
            support[row["id"]] = users
            continue
        target = _active(current, proposal.get("target_id"))
        losers = (
            [loser for loser in payload["conflict_item_ids"] if loser != target["id"]]
            if action == "resolve_conflict"
            else []
        )
        ids = {target["id"], *losers}
        if ids & touched:
            raise OverlayError("overlapping_proposals")
        touched |= ids
        for loser in losers:
            _active(current, loser)
            remove.add(loser)
        if action == "retire":
            remove.add(target["id"])
        elif action in ("update", "resolve_conflict"):
            replace[target["id"]] = _row(target["id"], int(target["revision"]) + 1, payload, proposal, stamp)
            support[target["id"]] = users
        else:
            raise OverlayError("unsupported_action")
    return CandidateOverlay(
        proposal_ids=tuple(p["id"] for p in proposals),
        replace=replace,
        add=tuple(add),
        remove=frozenset(remove),
        support=support,
    )


def apply_overlay(rows: Sequence[Mapping], overlay: CandidateOverlay | None) -> list[dict]:
    if overlay is None:
        return [dict(r) for r in rows]
    kept = [dict(overlay.replace.get(r["id"], r)) for r in rows if r["id"] not in overlay.remove]
    return kept + [dict(r) for r in overlay.add]
