from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from app.coordination import CoordinationUnavailable, coordination

logger = logging.getLogger(__name__)

REVIEW_HELD = "held"
REVIEW_IN_FLIGHT = "in_flight"

_FALLBACK_TTL_S = 1800


def _lease_name(submission_id: str) -> str:
    return f"store-review:{submission_id}"


def _ttl_s() -> int:
    from app.instance_config import get_guardrails_stuck_review_grace_seconds

    grace = get_guardrails_stuck_review_grace_seconds()
    return grace if grace > 0 else _FALLBACK_TTL_S


def mark_scheduled(submission_id: str) -> str | None:
    token = uuid4().hex
    if coordination().lease_acquire(_lease_name(submission_id), token, ttl_s=_ttl_s()):
        return token
    return None


def mark_scheduled_best_effort(submission_id: str) -> str | None:
    try:
        return mark_scheduled(submission_id)
    except CoordinationUnavailable:
        logger.warning("store review marker for %s not recorded: coordination backend unavailable", submission_id)
        return None


def clear(submission_id: str, token: str | None) -> None:
    if token is None:
        return
    try:
        coordination().lease_release(_lease_name(submission_id), token)
    except CoordinationUnavailable:
        logger.warning("store review marker for %s not cleared: coordination backend unavailable", submission_id)


def clear_any(submission_id: str) -> None:
    try:
        owner = coordination().lease_owner(_lease_name(submission_id))
        if owner is not None:
            coordination().lease_release(_lease_name(submission_id), owner)
    except CoordinationUnavailable:
        logger.warning("store review marker for %s not cleared: coordination backend unavailable", submission_id)


def is_in_flight(submission_id: str) -> bool:
    return coordination().lease_owner(_lease_name(submission_id)) is not None


def may_write_verdict(submission_id: str, token: str | None) -> bool:
    owner = coordination().lease_owner(_lease_name(submission_id))
    return owner is None or owner == token


def review_state(sub: Mapping[str, Any]) -> str | None:
    if sub.get("status") != "pending_llm":
        return None
    try:
        return REVIEW_IN_FLIGHT if is_in_flight(sub["id"]) else REVIEW_HELD
    except CoordinationUnavailable:
        return None
