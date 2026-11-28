from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.worker.kinds_agent_job_deliveries import BATCH_SIZE, backoff_seconds

logger = logging.getLogger(__name__)

KIND = "service-problem-posts"
CLAIM_LEASE_S = 120
WALL_SECONDS = 45
KEEP_DAYS = 30

Send = Callable[[str, dict[str, Any]], bool]


def run_service_problem_posts(payload: dict, *, repo: Any = None, send: Send | None = None) -> dict[str, Any]:
    from app.services.service_problems import deliver_post

    if repo is None:
        from src.repositories import service_problem_posts_repo, use_pg

        if not use_pg():
            return {"status": "skipped", "reason": "requires_postgres_backend"}
        repo = service_problem_posts_repo()
    counts = {"delivered": 0, "retry": 0, "dead": 0, "discarded": 0, "pruned": repo.prune(KEEP_DAYS)}
    deadline = time.monotonic() + WALL_SECONDS
    for _ in range(BATCH_SIZE):
        if time.monotonic() >= deadline:
            break
        token = uuid.uuid4().hex
        post = repo.claim_next(CLAIM_LEASE_S, token)
        if post is None:
            break
        try:
            outcome = deliver_post(post, token, repo=repo, send=send)
        except Exception:
            logger.warning("service-problem-posts: post %s failed", post["id"], exc_info=True)
            next_attempt = datetime.now(UTC) + timedelta(seconds=backoff_seconds(int(post["attempts"])))
            repo.retry(post["id"], token, next_attempt, "deliver_raised")
            outcome = "retry"
        counts[outcome] += 1
    return {"status": "ok", **counts}
