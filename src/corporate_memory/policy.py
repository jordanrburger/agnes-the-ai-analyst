from __future__ import annotations

from typing import Any

from src.corporate_memory.check_scoring import got_worse
from src.corporate_memory.scope import ALL, widens
from src.repositories.improvement_proposals_pg import PASSED_TO_OWNERS_KEY

AUTO_ACTIONS = frozenset({"create", "update"})
OWNER_ACTIONS = frozenset({"resolve_conflict", "update"})
SCOPE_KEEPING_ACTIONS = frozenset({"update", "resolve_conflict"})
ORG_WIDE_HINT = "org-wide"
TEAM_HINT = "team"
AUTO_AUDIENCE_HINTS = frozenset({ORG_WIDE_HINT, TEAM_HINT})
IMPROVEMENT_AGENT_ACTOR = "improvement-agent"
CONFLICT_AWARE_KEY = "conflict_aware"
ALREADY_KNOWN_ACTIONS = frozenset({"create"})
ALREADY_KNOWN_BAR = 1.0
PROMOTION_EVIDENCE = "promotion"
DEFINED_TERMS_KEY = "defined_terms"
SCOPE_HELD_KEY = "scope_held"
TEAM_EVIDENCE_KEY = "team_hinted_evidence"
OUTSIDE_LISTED_GROUPS_KEY = "outside_listed_groups"


def _legacy_agent_update(proposal: dict[str, Any], payload: dict[str, Any]) -> bool:
    return (
        proposal.get("action") == "update"
        and proposal.get("created_by") == IMPROVEMENT_AGENT_ACTOR
        and not payload.get(CONFLICT_AWARE_KEY)
    )


def _trusted_upstream(proposal: dict[str, Any], payload: dict[str, Any], config: dict[str, Any]) -> bool:
    return bool(
        config.get("trust_upstream_approval")
        and payload.get("approved_upstream")
        and proposal.get("action") in AUTO_ACTIONS
        and proposal.get("status") == "verified"
        and not proposal.get("directive_findings")
        and len(payload.get("domain_ids") or []) == 1
        and not payload.get("conflict_item_ids")
        and payload.get("audience_hint") in (None, ORG_WIDE_HINT)
    )


def _owner_resolves(proposal: dict[str, Any], payload: dict[str, Any], config: dict[str, Any]) -> bool:
    return bool(
        config.get("approval_policy") == "auto"
        and proposal.get("action") in OWNER_ACTIONS
        and proposal.get("status") == "verified"
        and not proposal.get("directive_findings")
        and len(payload.get("domain_ids") or []) == 1
        and payload.get("audience_hint") in (None, ORG_WIDE_HINT)
    )


def _auto_hint(payload: dict[str, Any], config: dict[str, Any]) -> bool:
    hint = payload.get("audience_hint")
    if hint is None:
        return True
    allowed = config.get("auto_audience_hints") or (ORG_WIDE_HINT,)
    return hint in AUTO_AUDIENCE_HINTS and hint in allowed


def may_auto_apply(config: dict[str, Any] | None) -> bool:
    return bool(config and (config.get("approval_policy") == "auto" or config.get("trust_upstream_approval")))


def _contradicts(proposal: dict[str, Any], payload: dict[str, Any]) -> bool:
    return proposal.get("action") == "resolve_conflict" or bool(payload.get("conflict_item_ids"))


def holds_promotion(proposal: dict[str, Any]) -> bool:
    return any(
        e.get("evidence_kind") == PROMOTION_EVIDENCE and e.get("withdrawn_at") is None
        for e in proposal.get("evidence") or []
    )


def widened_scope(proposal: dict[str, Any], target_scope: str | None) -> str | None:
    if proposal.get("action") not in SCOPE_KEEPING_ACTIONS or target_scope is None:
        return None
    proposed = str((proposal.get("payload") or {}).get("scope") or ALL)
    return target_scope if widens(target_scope, proposed) else None


def _supports(evidence: dict[str, Any]) -> bool:
    from src.repositories.improvement_proposals_pg import NOT_SUPPORT_KINDS, SOURCE_GAP_SIGNAL

    return (
        bool(evidence.get("user_id"))
        and evidence.get("confirmed_by_user") is not False
        and evidence.get("withdrawn_at") is None
        and evidence.get("evidence_kind") not in NOT_SUPPORT_KINDS
        and evidence.get("signal_kind") != SOURCE_GAP_SIGNAL
    )


def counted_support(proposal: dict[str, Any]) -> int:
    from src.corporate_memory.knowledge_scope import team_hint_scope_on

    support = int(proposal.get("support_distinct_users") or 0)
    payload = proposal.get("payload") or {}
    team = {tuple(pair) for pair in payload.get(TEAM_EVIDENCE_KEY) or []}
    if not team or not team_hint_scope_on() or str(payload.get("scope") or ALL) != ALL:
        return support
    people = {
        str(e["user_id"])
        for e in proposal.get("evidence") or []
        if _supports(e) and (str(e.get("source") or ""), str(e.get("thread_id") or "")) not in team
    }
    return min(support, len(people))


def policy_decision(
    proposal: dict[str, Any],
    config: dict[str, Any] | None,
    *,
    manifest_unknown: bool = False,
    owner: str | None = None,
    target_scope: str | None = None,
) -> str:
    if (proposal.get("target_kind") or "memory") != "memory":
        return "review"
    if holds_promotion(proposal):
        return "review"
    if not config:
        return "review"
    if manifest_unknown:
        return "review"
    payload = proposal.get("payload") or {}
    if payload.get("admin_only") is True:
        return "review"
    if payload.get(PASSED_TO_OWNERS_KEY):
        return "review"
    if payload.get(DEFINED_TERMS_KEY):
        return "review"
    if payload.get(SCOPE_HELD_KEY):
        return "review"
    if _legacy_agent_update(proposal, payload):
        return "review"
    if widened_scope(proposal, target_scope) is not None:
        return "review"
    if _contradicts(proposal, payload):
        resolves = proposal.get("action") == "resolve_conflict" and _owner_resolves(proposal, payload, config)
        return "auto" if owner and resolves else "review"
    if owner and _owner_resolves(proposal, payload, config):
        return "auto"
    if _trusted_upstream(proposal, payload, config):
        return "auto"
    if config.get("approval_policy") != "auto":
        return "review"
    if proposal.get("action") not in AUTO_ACTIONS:
        return "review"
    if proposal.get("status") != "verified":
        return "review"
    if counted_support(proposal) < int(config.get("min_distinct_users") or 2):
        return "review"
    if proposal.get("directive_findings"):
        return "review"
    if len(payload.get("domain_ids") or []) != 1:
        return "review"
    if payload.get("conflict_item_ids"):
        return "review"
    if not _auto_hint(payload, config):
        return "review"
    return "auto"


def settles_unproven(config: dict[str, Any] | None) -> bool:
    return bool(config and config.get("approval_policy") == "auto" and config.get("settle_unproven"))


def fair_scoring(config: dict[str, Any] | None) -> bool:
    return bool(config and config.get("check_fair_scoring"))


def redrafts_unproven(proposal: dict[str, Any], config: dict[str, Any] | None) -> bool:
    return (proposal.get("target_kind") or "memory") == "memory" and settles_unproven(config)


def already_known(proposal: dict[str, Any], config: dict[str, Any] | None, evaluation: dict[str, Any] | None) -> bool:
    if (proposal.get("target_kind") or "memory") != "memory" or not settles_unproven(config):
        return False
    payload = proposal.get("payload") or {}
    if proposal.get("action") not in ALREADY_KNOWN_ACTIONS or proposal.get("status") != "unverified":
        return False
    held = payload.get(DEFINED_TERMS_KEY) or payload.get(SCOPE_HELD_KEY)
    if payload.get("admin_only") is True or _contradicts(proposal, payload) or held:
        return False
    if not evaluation or (evaluation.get("status"), evaluation.get("reason")) != ("unverified", "no_lift"):
        return False
    baseline, candidate = evaluation.get("baseline_rate"), evaluation.get("candidate_rate")
    if baseline is None or got_worse(float(baseline), ALREADY_KNOWN_BAR):
        return False
    return candidate is None or not got_worse(float(baseline), float(candidate))
