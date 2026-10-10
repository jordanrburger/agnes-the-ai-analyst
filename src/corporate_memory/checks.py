from __future__ import annotations

from collections.abc import Sequence

CHECKS_MILESTONE = "M4"


def request_memory_checks(proposal_ids: Sequence[str]) -> dict:
    return {"status": "not_available", "milestone": CHECKS_MILESTONE, "proposal_ids": list(proposal_ids)}
