from __future__ import annotations

import time

from fastapi import HTTPException

PEOPLE_SEARCH_MAX = 10
PEOPLE_SEARCH_PER_MINUTE = 30


def _check_rate(bucket: str, user_id: str) -> None:
    from app.coordination.factory import coordination

    window = int(time.time() // 60)
    try:
        used = coordination().incr(f"{bucket}:{user_id}:{window}", ttl_s=120)
    except Exception:  # noqa: BLE001
        return
    if used > PEOPLE_SEARCH_PER_MINUTE:
        raise HTTPException(
            status_code=429,
            detail={
                "error": "rate_limited",
                "message": f"At most {PEOPLE_SEARCH_PER_MINUTE} people searches a minute. Try again shortly.",
            },
        )


def search_people(bucket: str, caller_id: str, q: str, limit: int = PEOPLE_SEARCH_MAX) -> list[dict]:
    from src.repositories import users_repo

    query = q.strip()
    if len(query) < 2 or len(query) > 64:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_query", "message": "q must be 2-64 characters"},
        )
    _check_rate(bucket, caller_id)
    return users_repo().search_people(query, exclude_user_id=caller_id, limit=min(limit, PEOPLE_SEARCH_MAX))
