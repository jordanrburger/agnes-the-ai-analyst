from __future__ import annotations

import json
import logging
import math
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.coordination import CoordinationUnavailable, coordination

from . import llm_review
from .craft_review import CraftCaller, CraftUnavailable, craft_fingerprint
from .lint_corpus import CorpusDoc

if TYPE_CHECKING:
    from .skill_lint import LintFinding

logger = logging.getLogger(__name__)

VERDICT_TTL_S = 900
_VERDICT_KEY = "store-dryrun-verdict:"
_CRAFT_KEY = "store-dryrun-craft:"
_BUCKET_KEY = "store-dryrun-review:user:"
_CRAFT_BUCKET_KEY = "store-dryrun-craft:user:"
_UNAVAILABLE_RETRY_S = 60

_flights: dict[str, tuple[threading.Lock, list[int]]] = {}
_flights_guard = threading.Lock()


class DryRunReviewLimited(Exception):
    def __init__(self, retry_after_s: int) -> None:
        super().__init__("dryrun_review_rate_limited")
        self.retry_after_s = retry_after_s


@contextmanager
def _single_flight(key: str) -> Iterator[None]:
    with _flights_guard:
        lock, waiters = _flights.setdefault(key, (threading.Lock(), [0]))
        waiters[0] += 1
    try:
        with lock:
            yield
    finally:
        with _flights_guard:
            waiters[0] -= 1
            if waiters[0] == 0:
                _flights.pop(key, None)


def _stored(key: str) -> Any:
    try:
        raw = coordination().kv_get(key)
    except CoordinationUnavailable:
        return None
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _store(key: str, value: Any) -> None:
    try:
        coordination().kv_set(key, json.dumps(value), ttl_s=VERDICT_TTL_S)
    except (CoordinationUnavailable, TypeError, ValueError):
        logger.warning("dry-run review result not kept for reuse", exc_info=True)


def _reusable(verdict: dict[str, Any]) -> bool:
    return (
        llm_review.uses_gate_rules(verdict)
        and not verdict.get("error")
        and not (verdict.get("second_opinion") or {}).get("error")
    )


def _admit(bucket: str, user_id: str) -> None:
    from app.instance_config import get_guardrails_dryrun_reviews_per_hour

    per_hour = get_guardrails_dryrun_reviews_per_hour()
    if per_hour <= 0:
        return
    burst = math.ceil(per_hour / 2)
    try:
        wait = coordination().bucket_take(
            bucket + user_id,
            capacity=burst,
            refill_s=3600.0 / max(1, per_hour - burst),
            ttl_s=7200,
        )
    except CoordinationUnavailable:
        logger.warning("dry-run review limit: coordination backend unavailable, refusing the review")
        raise DryRunReviewLimited(_UNAVAILABLE_RETRY_S) from None
    if wait > 0:
        raise DryRunReviewLimited(max(1, math.ceil(wait)))


def craft_caller(craft: CraftCaller | None, *, user_id: str) -> CraftCaller | None:
    if craft is None:
        return None

    def _caller(entity: dict[str, Any], skill_md: str, candidates: list[tuple[CorpusDoc, float]]) -> list[LintFinding]:
        fingerprint = craft_fingerprint(entity, skill_md, candidates)
        key = _CRAFT_KEY + fingerprint
        with _single_flight(key):
            earlier = _stored(key)
            if isinstance(earlier, list):
                return earlier
            try:
                _admit(_CRAFT_BUCKET_KEY, user_id)
            except DryRunReviewLimited:
                raise CraftUnavailable("dryrun_review_rate_limited") from None
            findings = craft(entity, skill_md, candidates)
            _store(key, findings)
            return findings

    return _caller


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
    key = _VERDICT_KEY + fingerprint
    with _single_flight(key):
        earlier = _stored(key)
        if isinstance(earlier, dict):
            return {**earlier, "reused_earlier_review": True}
        _admit(_BUCKET_KEY, user_id)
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
            _store(key, verdict)
        return verdict
