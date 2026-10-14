from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable, Mapping

from app.auth.system_users import MEMORY_CHECK_RUNNER_USER_EMAIL, is_check_runner
from src.corporate_memory.delivery import AUDIENCE_ALL, DeliveryAudience, delivery_enabled, memory_items_rows_for
from src.corporate_memory.overlay import CheckDelivery, OverlayError, build_overlay

logger = logging.getLogger(__name__)
EVALUATING = "evaluating"
MEMORY = "memory"
CANDIDATE_ARM = "candidate"
BASELINE_ARM = "baseline"
RECHECK = "recheck"
ACTIVE = "active"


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


def check_audience(payload: Mapping, *, domain_ids: frozenset[str]) -> DeliveryAudience | None:
    if str(payload.get("audience") or AUDIENCE_ALL) != AUDIENCE_ALL:
        return None
    named = frozenset(str(d) for d in payload.get("domain_ids") or ())
    readers = (named & domain_ids) | live_domain_ids(named - domain_ids)
    if named and not readers:
        return None
    return DeliveryAudience(groups=frozenset(), domain_ids=frozenset(domain_ids) | readers, scope=_runner_scope())


def _runner_scope():
    from src.repositories import users_repo
    from src.sharepoint_access.scope import read_scope_for_user, sp_enforced_now

    if not sp_enforced_now():
        return None
    runner = users_repo().get_by_email(MEMORY_CHECK_RUNNER_USER_EMAIL)
    return read_scope_for_user(runner or {})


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

    item = memory_items_repo().get(str(evaluation.get("item_id") or ""))
    if item is None or item["status"] != ACTIVE or item["revision"] != evaluation.get("item_revision"):
        return None
    audience = recheck_audience(item, domain_ids=runner_domain_ids())
    if audience is None:
        return None
    return CheckDelivery(session_id=session_id, arm=BASELINE_ARM, audience=audience, overlay=None)


def check_delivery_for_session(session_id: str | None, user_email: str | None) -> CheckDelivery | None:
    if not session_id or not is_check_runner(user_email) or not delivery_enabled():
        return None
    from src.repositories import improvement_proposals_repo, memory_checks_repo

    checks = memory_checks_repo()
    attempt = checks.attempt_for_session(session_id)
    if attempt is None:
        return None
    evaluation = checks.get_evaluation(attempt["evaluation_id"])
    if evaluation is not None and evaluation.get("trigger") == RECHECK:
        return _recheck_delivery(session_id, evaluation)
    proposals = improvement_proposals_repo()
    subject = proposals.get(evaluation["proposal_id"]) if evaluation else None
    if subject is None or (subject.get("target_kind") or MEMORY) != MEMORY:
        return None
    audience = check_audience(subject.get("payload") or {}, domain_ids=runner_domain_ids())
    if audience is None:
        return None
    if attempt["arm"] != CANDIDATE_ARM:
        return CheckDelivery(session_id=session_id, arm=BASELINE_ARM, audience=audience, overlay=None)
    proposal_ids = list(dict.fromkeys(attempt.get("proposal_ids") or []))
    named = [proposals.get(pid) for pid in proposal_ids]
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
