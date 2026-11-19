from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable, Mapping

from app.auth.system_users import MEMORY_CHECK_RUNNER_USER_EMAIL, is_check_runner
from src.corporate_memory.delivery import AUDIENCE_ALL, DeliveryAudience, delivery_enabled, memory_items_rows_for
from src.corporate_memory.overlay import CheckDelivery, OverlayError, build_overlay
from src.corporate_memory.knowledge_scope import group_checks_on, knowledge_groups_on, team_hint_scope_on
from src.corporate_memory.scope import KIND_GROUP, MemoryReader, Scope

logger = logging.getLogger(__name__)
EVALUATING = "evaluating"
MEMORY = "memory"
SKILL = "skill"
CANDIDATE_ARM = "candidate"
BASELINE_ARM = "baseline"
RECHECK = "recheck"
ACTIVE = "active"
AUDIENCE_NOT_CHECKABLE = "audience_not_checkable"
AUDIENCE_GROUP_UNAVAILABLE = "audience_group_unavailable"
DOMAINS_DELETED = "domains_deleted"
NO_DOMAIN = "no_domain"


def runner_domain_ids() -> frozenset[str]:
    from app.auth.access import _allowed_ids_for_user
    from app.resource_types import ResourceType
    from src.repositories import users_repo

    runner = users_repo().get_by_email(MEMORY_CHECK_RUNNER_USER_EMAIL)
    if not runner:
        return frozenset()
    return frozenset(_allowed_ids_for_user(runner["id"], ResourceType.MEMORY_DOMAIN.value))


def live_domain_ids(domain_ids: Iterable[str]) -> frozenset[str]:
    from src.repositories import memory_domains_repo

    wanted = frozenset(domain_ids)
    if not wanted:
        return wanted
    domains = memory_domains_repo()
    return frozenset(d for d in wanted if domains.get(d) is not None)


def _group_id(subject: Mapping) -> str | None:
    try:
        parsed = Scope.parse(str(subject.get("scope") or AUDIENCE_ALL))
    except ValueError:
        return None
    return parsed.group_id if parsed.kind == KIND_GROUP else None


def unavailable_groups(group_ids: Iterable[str]) -> frozenset[str]:
    from src.repositories import user_group_members_repo, user_groups_repo

    wanted = list(dict.fromkeys(str(g) for g in group_ids if g))
    if not wanted:
        return frozenset()
    groups = user_groups_repo()
    active = user_group_members_repo().list_active_member_ids_by_group(wanted)
    return frozenset(g for g in wanted if not active.get(g) or groups.get(g) is None)


def check_blocked_scopes(scopes: Iterable[str]) -> frozenset[str]:
    if not group_checks_on():
        return frozenset()
    by_scope = {scope: _group_id({"scope": scope}) for scope in set(scopes)}
    gone = unavailable_groups(g for g in by_scope.values() if g)
    return frozenset(scope for scope, group_id in by_scope.items() if group_id in gone)


def _members_reader(group_id: str) -> MemoryReader | None:
    if group_id in unavailable_groups((group_id,)):
        return None
    return MemoryReader.member((group_id,))


def _check_reader(subject: Mapping) -> MemoryReader | None:
    if str(subject.get("scope") or AUDIENCE_ALL) == AUDIENCE_ALL:
        return MemoryReader.member(())
    group_id = _group_id(subject)
    if group_id is None:
        return None
    if group_checks_on():
        return _members_reader(group_id)
    if not (knowledge_groups_on() or team_hint_scope_on()):
        return None
    from src.repositories import user_groups_repo

    if user_groups_repo().get(group_id) is None:
        return None
    return MemoryReader.member((group_id,))


def check_audience(payload: Mapping, *, domain_ids: frozenset[str]) -> DeliveryAudience | None:
    reader = _check_reader(payload)
    if reader is None:
        return None
    named = frozenset(str(d) for d in payload.get("domain_ids") or ())
    readers = (named & domain_ids) | live_domain_ids(named - domain_ids)
    if named and not readers:
        return None
    return DeliveryAudience(reader=reader, domain_ids=frozenset(domain_ids) | readers)


def not_checkable_reason(subject: Mapping) -> str:
    if _check_reader(subject) is None:
        if group_checks_on() and _group_id(subject) is not None:
            return AUDIENCE_GROUP_UNAVAILABLE
        return AUDIENCE_NOT_CHECKABLE
    return DOMAINS_DELETED if subject.get("domain_ids") else NO_DOMAIN


def rules_fingerprint(files: Mapping[str, str]) -> str:
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode())
        digest.update(b"\0")
        digest.update(files[name].encode())
        digest.update(b"\0")
    return digest.hexdigest()


def recheck_audience(item: Mapping, *, domain_ids: frozenset[str]) -> DeliveryAudience | None:
    if not item.get("domain_ids"):
        return None
    return check_audience(item, domain_ids=domain_ids)


def _recheck_delivery(session_id: str, evaluation: Mapping) -> CheckDelivery | None:
    from src.repositories import memory_items_repo

    item = memory_items_repo().get(str(evaluation.get("item_id") or ""), reader=MemoryReader.organisation())
    if item is None or item["status"] != ACTIVE or item["revision"] != evaluation.get("item_revision"):
        return None
    audience = recheck_audience(item, domain_ids=runner_domain_ids())
    if audience is None:
        return None
    return CheckDelivery(session_id=session_id, arm=BASELINE_ARM, audience=audience, overlay=None)


def _skill_delivery(
    session_id: str, user_email: str, arm: str, proposal: Mapping, audience: DeliveryAudience
) -> CheckDelivery:
    from src.session_analysis.skill_checks import arm_skill, landed

    skill = arm_skill(proposal, arm)
    if skill is not None and not landed(session_id, user_email, skill):
        skill = None
    return CheckDelivery(
        session_id=session_id,
        arm=CANDIDATE_ARM if arm == CANDIDATE_ARM else BASELINE_ARM,
        audience=audience,
        overlay=None,
        skill_fingerprint=skill.fingerprint() if skill else None,
    )


def check_delivery_for_session(session_id: str | None, user_email: str | None) -> CheckDelivery | None:
    if not session_id or not is_check_runner(user_email) or not delivery_enabled():
        return None
    from src.repositories import improvement_proposals_repo, memory_checks_repo

    checks = memory_checks_repo()
    attempt = checks.attempt_for_session(session_id, reader=MemoryReader.organisation())
    if attempt is None:
        return None
    evaluation = checks.get_evaluation(attempt["evaluation_id"], reader=MemoryReader.organisation())
    if evaluation is not None and evaluation.get("trigger") == RECHECK:
        return _recheck_delivery(session_id, evaluation)
    proposals = improvement_proposals_repo()
    subject = proposals.get(evaluation["proposal_id"], reader=MemoryReader.organisation()) if evaluation else None
    if subject is None or (subject.get("target_kind") or MEMORY) not in (MEMORY, SKILL):
        return None
    audience = check_audience(subject.get("payload") or {}, domain_ids=runner_domain_ids())
    if audience is None:
        return None
    if subject.get("target_kind") == SKILL:
        return _skill_delivery(session_id, str(user_email), attempt["arm"], subject, audience)
    if attempt["arm"] != CANDIDATE_ARM:
        return CheckDelivery(session_id=session_id, arm=BASELINE_ARM, audience=audience, overlay=None)
    proposal_ids = list(dict.fromkeys(attempt.get("proposal_ids") or []))
    named = [proposals.get(pid, reader=MemoryReader.organisation()) for pid in proposal_ids]
    if not named or any(p is None or p["status"] != EVALUATING for p in named):
        return CheckDelivery(session_id=session_id, arm=CANDIDATE_ARM, audience=audience, overlay=None)
    targets = [p.get("target_id") for p in named] + [
        loser for p in named for loser in (p.get("payload") or {}).get("conflict_item_ids") or []
    ]
    try:
        overlay = build_overlay(named, memory_items_rows_for(targets))
    except OverlayError as exc:
        logger.info("memory check %s: overlay refused (%s)", session_id, exc.code)
        overlay = None
    return CheckDelivery(session_id=session_id, arm=CANDIDATE_ARM, audience=audience, overlay=overlay)
