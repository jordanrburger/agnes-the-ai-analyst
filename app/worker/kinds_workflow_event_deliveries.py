from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.worker.kinds_agent_job_deliveries import BATCH_SIZE, DELIVERY_LEASE_S, MAX_ATTEMPTS, backoff_seconds

logger = logging.getLogger(__name__)

KIND = "workflow-event-deliveries"

Post = Callable[[str, str, dict], int]


def _post(url: str, secret: str, payload: dict) -> int:
    from app.chat.webhook_delivery import post_signed_once

    return post_signed_once(url, secret, payload)


def run_workflow_event_deliveries(payload: dict, *, repo: Any = None, post: Post | None = None) -> dict[str, Any]:
    if repo is None:
        from src.repositories import use_pg, workflow_event_webhooks_repo

        if not use_pg():
            return {"status": "skipped", "reason": "requires_postgres_backend"}
        repo = workflow_event_webhooks_repo()
    discarded = repo.discard_stale()
    from app.instance_config import get_agent_workflows_enabled

    if not get_agent_workflows_enabled():
        return {"status": "disabled", "discarded": discarded}
    from app.chat.webhook_delivery import webhook_max_failures

    send = post or _post
    counts = {"delivered": 0, "retry": 0, "dead": 0, "discarded": discarded}
    max_failures = webhook_max_failures()
    for event in repo.lease_due(BATCH_SIZE, DELIVERY_LEASE_S):
        hook = repo.get(event["workflow_artifact_id"])
        now = datetime.now(UTC)
        if hook is None or not hook["enabled"]:
            repo.mark_retry(event["id"], now + timedelta(seconds=backoff_seconds(1)), None, "webhook_disabled")
            continue
        status: int | None = None
        error: str | None = None
        try:
            status = send(hook["url"], hook["secret"], event["payload"])
            if not 200 <= status < 300:
                error = f"http_{status}"
        except ValueError:
            error = "url_refused"
        except Exception:
            logger.warning("workflow-event-deliveries: delivery %s failed", event["id"], exc_info=True)
            error = "request_failed"
        if error is None:
            repo.mark_delivered(event["id"], status)
            repo.record_success(hook["workflow_artifact_id"], status)
            counts["delivered"] += 1
            continue
        repo.record_failure(hook["workflow_artifact_id"], status, error, max_failures)
        if event["attempts"] >= MAX_ATTEMPTS:
            repo.mark_dead(event["id"], status, error)
            counts["dead"] += 1
        else:
            repo.mark_retry(event["id"], now + timedelta(seconds=backoff_seconds(event["attempts"])), status, error)
            counts["retry"] += 1
    return {"status": "ok", **counts}
