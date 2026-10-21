from __future__ import annotations

CANDIDATE_ID_PREFIX = "proposal:"


def candidate_item_id(proposal_id: str) -> str:
    return f"{CANDIDATE_ID_PREFIX}{proposal_id}"
