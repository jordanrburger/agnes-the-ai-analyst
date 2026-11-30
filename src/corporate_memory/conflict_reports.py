from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy.engine import Connection

from src.corporate_memory.conflict_owner import RESOLVE_CONFLICT, contradicted_item_ids
from src.corporate_memory.scope import ALL, MemoryReader

logger = logging.getLogger(__name__)

OTHER_VERSIONS_KEY = "other_versions"
MAX_OTHER_VERSIONS = 5
SCREENED_KEY = "conflict_screened"
GAP_ONLY_KEYS = ("gap_kind", "metric_id", "owner_user_id", "routed_to")


def disputed_item_ids(target_id: str | None, conflict_item_ids: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(str(i) for i in [target_id, *conflict_item_ids] if i))


def open_conflict_ids(item_ids: Sequence[str], *, conn: Connection | None = None) -> list[str]:
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo().open_conflicts_about(item_ids, reader=MemoryReader.organisation(), conn=conn)


def is_held(proposal: Mapping[str, Any]) -> bool:
    from src.company_decisions.memory_conflicts import question_key_for
    from src.repositories import decision_requests_repo

    if (proposal.get("payload") or {}).get(SCREENED_KEY):
        return True
    return decision_requests_repo().find_open_for_key(question_key_for(str(proposal["id"]))) is not None


def shareable(evidence: Iterable[Mapping[str, Any]]) -> bool:
    from src.corporate_memory.proposal_dependencies import proposal_files
    from src.sharepoint_access.scope import sp_enforced_now

    if not sp_enforced_now():
        return True
    files = proposal_files({"evidence": list(evidence)})
    return not files.unknown and not files.files


def added_items(
    proposal: Mapping[str, Any], item_ids: Sequence[str], *, conn: Connection | None = None
) -> list[str] | None:
    from src.repositories import memory_items_repo

    named = set(contradicted_item_ids(dict(proposal)))
    extra = [i for i in dict.fromkeys(item_ids) if i and i not in named]
    scope = str((proposal.get("payload") or {}).get("scope") or ALL)
    items = memory_items_repo()
    for item_id in extra:
        item = items.get(item_id, conn=conn, reader=MemoryReader.organisation())
        if item is None or item.get("status") != "active" or str(item.get("scope") or ALL) != scope:
            return None
    return extra


def extend(proposal: Mapping[str, Any], extra: Sequence[str], *, conn: Connection | None = None) -> None:
    from src.repositories import improvement_proposals_repo

    if not extra:
        return
    listed = [str(i) for i in (proposal.get("payload") or {}).get("conflict_item_ids") or []]
    improvement_proposals_repo().set_payload_value(
        str(proposal["id"]), "conflict_item_ids", list(dict.fromkeys([*listed, *extra])), conn=conn
    )


def other_versions(payload: Mapping[str, Any]) -> list[str]:
    versions = payload.get(OTHER_VERSIONS_KEY)
    if not isinstance(versions, list):
        return []
    return [str(v.get("statement") or "") for v in versions if isinstance(v, dict) and v.get("statement")]


def note_version(
    proposal: Mapping[str, Any], statement: str, user_id: str | None, *, conn: Connection | None = None
) -> bool:
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import normalise_statement

    payload = proposal.get("payload") or {}
    wanted = normalise_statement(statement)
    known = {normalise_statement(str(payload.get("statement") or ""))}
    known |= {normalise_statement(v) for v in other_versions(payload)}
    if not wanted or wanted in known:
        return False
    versions = [v for v in payload.get(OTHER_VERSIONS_KEY) or [] if isinstance(v, dict)]
    if len(versions) >= MAX_OTHER_VERSIONS:
        return False
    versions.append({"statement": statement, "user_id": user_id})
    return improvement_proposals_repo().set_payload_value(str(proposal["id"]), OTHER_VERSIONS_KEY, versions, conn=conn)


def _misrouted() -> list[dict[str, Any]]:
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import TARGET_KIND_SOURCE_GAP

    rows = improvement_proposals_repo().open_for_target_kind(TARGET_KIND_SOURCE_GAP, reader=MemoryReader.organisation())
    return sorted(
        (r for r in rows if r.get("action") == RESOLVE_CONFLICT),
        key=lambda r: (r.get("created_at") is None, r.get("created_at"), r["id"]),
    )


def _destination(gap: Mapping[str, Any], payload: dict[str, Any], conn: Connection) -> tuple[dict, list[str]] | None:
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    proposals = improvement_proposals_repo()
    disputed = contradicted_item_ids({**gap, "payload": payload})
    for candidate_id in open_conflict_ids(disputed, conn=conn):
        if candidate_id == gap["id"]:
            continue
        candidate = proposals.lock(candidate_id, conn=conn)
        if candidate is None or candidate.get("status") not in OPEN_STATUSES:
            continue
        candidate_payload = candidate.get("payload") or {}
        if candidate_payload.get("admin_only") is True or not is_held(candidate):
            continue
        if str(candidate_payload.get("scope") or ALL) != str(payload.get("scope") or ALL):
            continue
        extra = added_items(candidate, disputed, conn=conn)
        if extra is not None:
            return candidate, extra
    return None


def _repair_one(gap_id: str, actor_id: str) -> tuple[str, str] | None:
    from src.knowledge_directive_scan import scan_for_agent_directives
    from src.repositories import improvement_proposals_repo, memory_items_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES, TARGET_KIND_SOURCE_GAP

    proposals = improvement_proposals_repo()
    reader = MemoryReader.organisation()
    with memory_items_repo().transaction() as conn:
        gap = proposals.lock(gap_id, conn=conn)
        if (
            gap is None
            or gap.get("target_kind") != TARGET_KIND_SOURCE_GAP
            or gap.get("action") != RESOLVE_CONFLICT
            or gap.get("status") not in OPEN_STATUSES
        ):
            return None
        payload = {k: v for k, v in (gap.get("payload") or {}).items() if k not in GAP_ONLY_KEYS}
        found = _destination(gap, payload, conn)
        if found is not None:
            joined, extra = found
            evidence = proposals.evidence_rows(gap_id, conn=conn, reader=reader)
            authors = [str(e["user_id"]) for e in evidence if e.get("user_id")]
            known = {
                str(e["user_id"])
                for e in proposals.evidence_rows(joined["id"], conn=conn, reader=reader)
                if e.get("user_id")
            }
            proposals.move_evidence(gap_id, joined["id"], conn=conn)
            proposals.mark_merged(gap_id, into=joined["id"], decided_by=actor_id, conn=conn)
            extend(joined, extra, conn=conn)
            if authors and authors[0] not in known and shareable(evidence):
                note_version(joined, str(payload.get("statement") or ""), authors[0], conn=conn)
            return "merged", str(joined["id"])
        statement = str(payload.get("statement") or "")
        proposals.move_to_memory(
            gap_id,
            payload=payload,
            directive_findings=[f.to_dict() for f in scan_for_agent_directives(statement)] if statement else [],
            conn=conn,
        )
        return "converted", gap_id


def repair_misrouted(actor_id: str, settle_one: Callable[[str], Any]) -> dict[str, Any]:
    converted: list[str] = []
    merged: list[dict[str, str]] = []
    for gap in _misrouted():
        try:
            done = _repair_one(str(gap["id"]), actor_id)
        except Exception:
            logger.exception("brain autopilot: source gap %s could not be turned into a contradiction", gap["id"])
            continue
        if done is None:
            continue
        outcome, proposal_id = done
        if outcome == "merged":
            merged.append({"source_gap_id": str(gap["id"]), "into": proposal_id})
        else:
            converted.append(proposal_id)
            settle_one(proposal_id)
        logger.info("brain autopilot: source gap %s %s as contradiction %s", gap["id"], outcome, proposal_id)
    return {"converted": converted, "merged": merged}
