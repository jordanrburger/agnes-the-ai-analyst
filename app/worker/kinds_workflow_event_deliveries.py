from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.worker.kinds_agent_job_deliveries import BATCH_SIZE, MAX_ATTEMPTS, backoff_seconds

logger = logging.getLogger(__name__)

KIND = "workflow-event-deliveries"
CLAIM_LEASE_S = 120
UNREADABLE_SECRET_DELAY_S = 300
WALL_SECONDS = 45
MAX_POST_TIMEOUT_S = 30.0

Post = Callable[[str, str, dict], int]


def _post(url: str, secret: str, payload: dict) -> int:
    from app.chat.webhook_delivery import _delivery_timeout_s, post_signed_once

    return post_signed_once(url, secret, payload, timeout_s=min(_delivery_timeout_s(), MAX_POST_TIMEOUT_S))


def _secret_of(hook: dict[str, Any]) -> str | None:
    from app.secrets_vault import decrypt_secret

    try:
        return decrypt_secret(bytes(hook["secret_enc"]))
    except Exception:
        logger.warning("workflow-event-deliveries: the signing secret is unreadable", exc_info=True)
        return None


def run_workflow_event_deliveries(payload: dict, *, repo: Any = None, post: Post | None = None) -> dict[str, Any]:
    if repo is None:
        from src.repositories import use_pg, workflow_event_webhooks_repo

        if not use_pg():
            return {"status": "skipped", "reason": "requires_postgres_backend"}
        repo = workflow_event_webhooks_repo()
    from app.instance_config import get_agent_workflows_enabled

    discarded = repo.discard_stale()
    if not get_agent_workflows_enabled():
        return {"status": "disabled", "discarded": discarded}
    from app.chat.webhook_delivery import webhook_max_failures

    send = post or _post
    counts = {"delivered": 0, "retry": 0, "dead": 0, "discarded": discarded}
    max_failures = webhook_max_failures()
    deadline = time.monotonic() + WALL_SECONDS
    for _ in range(BATCH_SIZE):
        if time.monotonic() >= deadline or not get_agent_workflows_enabled():
            break
        token = uuid.uuid4().hex
        event = repo.claim_next(CLAIM_LEASE_S, token)
        if event is None:
            break
        if event["attempts"] >= MAX_ATTEMPTS:
            repo.mark_dead(event["id"], token, None, "attempts_exhausted")
            counts["dead"] += 1
            continue
        hook = repo.get(event["workflow_artifact_id"])
        if hook is None or not hook["enabled"] or hook["generation"] != event["generation"]:
            repo.release(event["id"], token)
            continue
        secret = _secret_of(hook)
        if secret is None:
            repo.note_problem(hook["workflow_artifact_id"], hook["generation"], "secret_unreadable")
            repo.release(event["id"], token, UNREADABLE_SECRET_DELAY_S)
            continue
        attempt = repo.begin_attempt(event["id"], token)
        if attempt is None:
            continue
        status: int | None = None
        error: str | None = None
        try:
            status = send(hook["url"], secret, event["payload"])
            if not 200 <= status < 300:
                error = f"http_{status}"
        except ValueError:
            error = "url_refused"
        except Exception:
            logger.warning("workflow-event-deliveries: delivery %s failed", event["id"], exc_info=True)
            error = "request_failed"
        artifact_id, generation = hook["workflow_artifact_id"], hook["generation"]
        if error is None:
            if repo.mark_delivered(event["id"], token, status, artifact_id, generation):
                counts["delivered"] += 1
        elif attempt >= MAX_ATTEMPTS:
            if repo.mark_dead(event["id"], token, status, error, artifact_id, generation, max_failures):
                counts["dead"] += 1
        else:
            next_attempt = datetime.now(UTC) + timedelta(seconds=backoff_seconds(attempt))
            if repo.mark_retry(event["id"], token, next_attempt, status, error, artifact_id, generation, max_failures):
                counts["retry"] += 1
    return {"status": "ok", **counts}
