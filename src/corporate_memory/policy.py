from __future__ import annotations

from typing import Any

AUTO_ACTIONS = frozenset({"create", "update"})
ORG_WIDE_HINT = "org-wide"


def policy_decision(proposal: dict[str, Any], config: dict[str, Any] | None) -> str:
    if (proposal.get("target_kind") or "memory") != "memory":
        return "review"
    if not config or config.get("approval_policy") != "auto":
        return "review"
    payload = proposal.get("payload") or {}
    if proposal.get("action") not in AUTO_ACTIONS:
        return "review"
    if proposal.get("status") != "verified":
        return "review"
    if int(proposal.get("support_distinct_users") or 0) < int(config.get("min_distinct_users") or 2):
        return "review"
    if proposal.get("directive_findings"):
        return "review"
    if len(payload.get("domain_ids") or []) != 1:
        return "review"
    if payload.get("conflict_item_ids"):
        return "review"
    if payload.get("audience_hint") not in (None, ORG_WIDE_HINT):
        return "review"
    return "auto"
