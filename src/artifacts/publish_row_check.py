from __future__ import annotations

import hashlib
import json
from time import monotonic
from typing import Any

from src.artifacts import row_cap
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import Manifest, Query

UNAVAILABLE = "row_check_unavailable"
DEADLINE_DEFAULT_S = 20
VIEWER_REASON = (
    "the row cap was not checked at publish because each reader sees their own rows; "
    "a reader whose result is over the cap sees an error"
)


def fingerprint(query: Query) -> str:
    entry = {key: value for key, value in query.as_dict().items() if key != "description"}
    canonical = json.dumps(entry, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def changed(candidate: Manifest | None, head: Manifest | None) -> list[Query]:
    if candidate is None:
        return []
    before = {query.name: fingerprint(query) for query in (head.queries if head is not None else ())}
    return [query for query in candidate.queries if before.get(query.name) != fingerprint(query)]


def warning(query: str | None, reason: str) -> dict[str, Any]:
    return {"code": UNAVAILABLE, "query": query, "reason": reason}


def deadline_s(limits: dict) -> int:
    try:
        value = int(limits.get("publish_row_check_s") or DEADLINE_DEFAULT_S)
    except (TypeError, ValueError):
        value = DEADLINE_DEFAULT_S
    return max(1, value)


def check(
    live: Any,
    *,
    data_mode: str | None,
    identity_user_id: str | None,
    candidate: Manifest | None,
    head: Manifest | None,
) -> list[dict[str, Any]]:
    if data_mode not in ("shared", "viewer"):
        return []
    queries = changed(candidate, head)
    if not queries:
        return []
    if data_mode == "viewer":
        return [warning(None, VIEWER_REASON)]
    try:
        identity = live.row_check_identity(identity_user_id)
    except ArtifactError as exc:
        return [warning(query.name, exc.message) for query in queries]
    budget = deadline_s(live.limits)
    ends = monotonic() + budget
    warnings: list[dict[str, Any]] = []
    for query in queries:
        remaining = int(ends - monotonic())
        if remaining < 1:
            warnings.append(warning(query.name, f"the {budget} second deadline for checking at publish ran out"))
            continue
        try:
            live.check_row_cap(query, identity, timeout_s=remaining)
        except row_cap.PartialResult as exc:
            if exc.code == row_cap.CODE:
                raise
            warnings.append(warning(query.name, exc.message))
        except Exception as exc:
            warnings.append(warning(query.name, live.row_check_reason(exc)))
    return warnings


__all__ = ["DEADLINE_DEFAULT_S", "UNAVAILABLE", "changed", "check", "deadline_s", "fingerprint", "warning"]
