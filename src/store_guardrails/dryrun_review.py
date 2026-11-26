from __future__ import annotations

import json
import logging
import math
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.coordination import CoordinationUnavailable, coordination

from . import llm_review

logger = logging.getLogger(__name__)

VERDICT_TTL_S = 900
_VERDICT_KEY = "store-dryrun-verdict:"
_BUCKET_KEY = "store-dryrun-review:user:"
_UNAVAILABLE_RETRY_S = 60

_flights: dict[str, tuple[threading.Lock, list[int]]] = {}
_flights_guard = threading.Lock()


class DryRunReviewLimited(Exception):
    def __init__(self, retry_after_s: int) -> None:
        super().__init__("dryrun_review_rate_limited")
        self.retry_after_s = retry_after_s


@contextmanager
def _single_flight(fingerprint: str) -> Iterator[None]:
    with _flights_guard:
        lock, waiters = _flights.setdefault(fingerprint, (threading.Lock(), [0]))
        waiters[0] += 1
    try:
        with lock:
            yield
    finally:
        with _flights_guard:
            waiters[0] -= 1
            if waiters[0] == 0:
                _flights.pop(fingerprint, None)


def _stored(fingerprint: str) -> dict[str, Any] | None:
    try:
        raw = coordination().kv_get(_VERDICT_KEY + fingerprint)
    except CoordinationUnavailable:
        return None
    if raw is None:
        return None
    try:
        verdict = json.loads(raw)
    except ValueError:
        return None
    return verdict if isinstance(verdict, dict) else None


def _store(fingerprint: str, verdict: dict[str, Any]) -> None:
    try:
        coordination().kv_set(_VERDICT_KEY + fingerprint, json.dumps(verdict), ttl_s=VERDICT_TTL_S)
    except (CoordinationUnavailable, TypeError, ValueError):
        logger.warning("dry-run review verdict not kept for reuse", exc_info=True)


def _reusable(verdict: dict[str, Any]) -> bool:
    return (
        llm_review.uses_gate_rules(verdict)
        and not verdict.get("error")
        and not (verdict.get("second_opinion") or {}).get("error")
    )


def _admit(user_id: str) -> None:
    from app.instance_config import get_guardrails_dryrun_reviews_per_hour

    per_hour = get_guardrails_dryrun_reviews_per_hour()
    if per_hour <= 0:
        return
    try:
        wait = coordination().bucket_take(
            _BUCKET_KEY + user_id,
            capacity=per_hour,
            refill_s=3600.0 / per_hour,
            ttl_s=7200,
        )
    except CoordinationUnavailable:
        logger.warning("dry-run review limit: coordination backend unavailable, refusing the review")
        raise DryRunReviewLimited(_UNAVAILABLE_RETRY_S) from None
    if wait > 0:
        raise DryRunReviewLimited(max(1, math.ceil(wait)))


def review(
    plugin_dir: Path,
    *,
    type_: str,
    name: str,
    description: str | None,
    api_key: str,
    model: str,
    user_id: str,
) -> dict[str, Any]:
    fingerprint = llm_review.review_fingerprint(
        plugin_dir, type_=type_, name=name, version="", description=description, model=model
    )
    with _single_flight(fingerprint):
        earlier = _stored(fingerprint)
        if earlier is not None:
            return {**earlier, "reused_earlier_review": True}
        _admit(user_id)
        verdict = llm_review.review_bundle(
            plugin_dir,
            type_=type_,
            name=name,
            version="",
            description=description,
            api_key=api_key,
            model=model,
        )
        if _reusable(verdict):
            _store(fingerprint, verdict)
        return verdict
