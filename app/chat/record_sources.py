from __future__ import annotations

import logging
import re
from typing import Any

from app.chat.sources import RECORD_KINDS
from src.memory_rules import SAFE_ITEM_ID_RE

logger = logging.getLogger(__name__)

DECISION_ID_RE = re.compile(r"^dec_[0-9a-f]{1,64}$")


def declares_records(sources: dict[str, Any]) -> bool:
    return any(claim.get("kind") in RECORD_KINDS for claim in sources.get("claims") or [])


def _claim_id(ref: object) -> str:
    words = str(ref or "").split()
    return words[0].strip("`") if words else ""


class RecordClaimResolver:
    def __init__(self, reader: Any, chat_id: Any) -> None:
        self._reader = reader
        self._chat_id = str(chat_id) if chat_id else ""
        self._memory: dict[str, tuple[int, str]] | None = None
        self._decisions: dict[str, str | None] = {}

    def memory(self, item_id: str) -> tuple[int, str] | None:
        if not SAFE_ITEM_ID_RE.match(item_id):
            return None
        if self._memory is None:
            self._memory = self._reached_and_visible()
        return self._memory.get(item_id)

    def _reached_and_visible(self) -> dict[str, tuple[int, str]]:
        from src.corporate_memory.delivery import audience_for, delivery_enabled, select_items
        from src.corporate_memory.usage import CHAT_SOURCE
        from src.repositories import memory_item_usage_repo

        if not self._chat_id or not delivery_enabled():
            return {}
        reached: dict[str, int] = {}
        for row in memory_item_usage_repo().list_for_thread(CHAT_SOURCE, self._chat_id):
            reached[row["item_id"]] = max(int(row["revision"]), reached.get(row["item_id"], 0))
        if not reached:
            return {}
        visible = {item["id"]: str(item.get("title") or "") for item in select_items(audience_for(self._reader))}
        return {item_id: (revision, visible[item_id]) for item_id, revision in reached.items() if item_id in visible}

    def decision(self, decision_id: str) -> str | None:
        if not DECISION_ID_RE.match(decision_id):
            return None
        if decision_id not in self._decisions:
            from src.company_decisions.errors import DecisionError
            from src.company_decisions.service import get_decision

            try:
                row = get_decision(self._reader, decision_id, person_credential=False)
                self._decisions[decision_id] = str(row.get("title") or "")
            except DecisionError:
                self._decisions[decision_id] = None
        return self._decisions[decision_id]


def attach_record_sources(sources: dict[str, Any], reader: Any, chat_id: Any) -> list[tuple[str, int]]:
    claims = sources.get("claims") or []
    if not declares_records(sources):
        return []
    others = [claim for claim in claims if claim.get("kind") not in RECORD_KINDS]
    if reader is None:
        sources["claims"] = others
        return []
    resolver = RecordClaimResolver(reader, chat_id)
    kept: list[dict[str, Any]] = []
    cited: list[tuple[str, int]] = []
    seen: set[tuple[str, str]] = set()
    try:
        for claim in claims:
            kind = claim.get("kind")
            if kind not in RECORD_KINDS:
                kept.append(claim)
                continue
            ref = _claim_id(claim.get("ref"))
            if (kind, ref) in seen:
                continue
            seen.add((kind, ref))
            if kind == "memory":
                found = resolver.memory(ref)
                if found is None:
                    continue
                revision, title = found
                cited.append((ref, revision))
            else:
                title = resolver.decision(ref)
                if title is None:
                    continue
            kept.append({"kind": kind, "ref": ref, "verified": True, "title": title})
    except Exception:
        logger.warning("record sources: resolution failed for session %s — claims dropped", chat_id, exc_info=True)
        sources["claims"] = others
        return []
    sources["claims"] = kept
    return cited
