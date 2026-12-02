from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from typing import Any

from src.corporate_memory.question_routing import owners_on
from src.repositories.improvement_proposals_pg import PASSED_TO_OWNERS_KEY as PASSED_KEY

REASON_MAX = 280


class HandoffError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def passed(proposal: Mapping[str, Any]) -> bool:
    return bool((proposal.get("payload") or {}).get(PASSED_KEY))


def decision_owner_may_decide(proposal: Mapping[str, Any], decided: Collection[str]) -> bool:
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES, TARGET_KIND_MEMORY

    payload = proposal.get("payload") or {}
    domains = {str(d) for d in payload.get("domain_ids") or []}
    return (
        owners_on()
        and proposal.get("target_kind") == TARGET_KIND_MEMORY
        and proposal.get("status") in OPEN_STATUSES
        and payload.get("admin_only") is not True
        and passed(proposal)
        and bool(domains)
        and domains <= set(decided)
    )


def decision_domains(user: Mapping[str, Any]) -> frozenset[str]:
    from src.company_decisions.rights import owned_domain_ids

    if not owners_on():
        return frozenset()
    owned = owned_domain_ids(dict(user))
    return frozenset() if owned is None else frozenset(owned)


def pass_to_owners(proposal_id: str, *, actor_id: str, curated: Collection[str] | None, reason: str) -> dict[str, Any]:
    from src.corporate_memory.curator_queue import decidable_domains
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo

    if not owners_on():
        raise HandoffError("not_found", 404)
    text = " ".join(str(reason or "").split())
    if not text:
        raise HandoffError("reason_required", 422)
    if len(text) > REASON_MAX:
        raise HandoffError("reason_too_long", 422)
    repo = improvement_proposals_repo()
    proposal = repo.get(proposal_id, reader=MemoryReader.organisation())
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES, TARGET_KIND_MEMORY

    if proposal is None or proposal.get("target_kind") != TARGET_KIND_MEMORY:
        raise HandoffError("proposal_not_found", 404)
    if curated is None or not decidable_domains(proposal, frozenset(curated)):
        raise HandoffError("not_a_curator", 403)

    if proposal.get("status") not in OPEN_STATUSES:
        raise HandoffError("proposal_decided", 409)
    if passed(proposal):
        raise HandoffError("already_passed", 409)
    marker = {"by": actor_id, "at": datetime.now(UTC).isoformat(), "reason": text}
    if not repo.set_payload_value(proposal_id, PASSED_KEY, marker):
        raise HandoffError("proposal_not_found", 404)
    found = repo.get(proposal_id, reader=MemoryReader.organisation())
    if found is None:
        raise HandoffError("proposal_not_found", 404)
    return found
