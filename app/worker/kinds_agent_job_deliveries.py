from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

KIND = "agent-job-deliveries"
DELIVERED = "delivered"
RETRY = "retry"
DEFERRED = "deferred"
PERMANENT = "permanent"
BATCH_SIZE = 50
DELIVERY_LEASE_S = 300
MAX_ATTEMPTS = 8
BASE_BACKOFF_S = 30
MAX_BACKOFF_S = 3600

Adapter = Callable[[dict[str, Any]], str]


def backoff_seconds(attempts: int) -> int:
    return int(min(BASE_BACKOFF_S * 2 ** max(attempts - 1, 0), MAX_BACKOFF_S))


def deliver_webhook(delivery: dict[str, Any]) -> str:
    from app.chat import webhook_delivery
    from src import repositories

    webhook = repositories.agent_webhooks_repo().get(delivery["destination_id"])
    if webhook is None or not webhook.get("active", True):
        return PERMANENT
    return DELIVERED if webhook_delivery.deliver(webhook, delivery["payload_json"]) else RETRY


def deliver_watch_relay(delivery: dict[str, Any]) -> str:
    from app.artifacts import watch_delivery
    from src import repositories

    channel = repositories.artifact_watches_repo().get_channel(delivery["destination_id"])
    if channel is None or not channel.get("active", True):
        return PERMANENT
    return watch_delivery.relay_agent_result_outcome(
        {**delivery["payload_json"], "channel_id": delivery["destination_id"]}
    )


def deliver_background_topic(delivery: dict[str, Any]) -> str:
    from app.chat.copilot_background_runs import deliver_result

    return deliver_result(delivery)


ADAPTERS: dict[str, Adapter] = {
    "webhook": deliver_webhook,
    "watch_relay": deliver_watch_relay,
    "background_topic": deliver_background_topic,
}


def run_agent_job_deliveries(
    payload: dict, *, repo: Any = None, adapters: Mapping[str, Adapter] | None = None
) -> dict[str, Any]:
    if repo is None:
        from src.repositories import agent_job_protocol_repo, use_pg

        if not use_pg():
            return {"status": "skipped", "reason": "requires_postgres_backend"}
        repo = agent_job_protocol_repo()
    table = ADAPTERS if adapters is None else adapters
    counts = {DELIVERED: 0, RETRY: 0, DEFERRED: 0, "dead": 0}
    for delivery in repo.lease_due_deliveries(BATCH_SIZE, DELIVERY_LEASE_S, MAX_ATTEMPTS):
        adapter = table.get(delivery["destination_type"])
        if adapter is None:
            outcome, error = PERMANENT, f"no adapter for {delivery['destination_type']}"
        else:
            try:
                outcome = adapter(delivery)
                error = outcome
            except Exception as exc:
                logger.warning("agent-job-deliveries: delivery %s raised", delivery["id"], exc_info=True)
                outcome, error = RETRY, type(exc).__name__
        token = delivery["claim_token"]
        if outcome == DELIVERED:
            repo.mark_delivered(delivery["id"], token)
            counts[DELIVERED] += 1
        elif outcome == DEFERRED:
            next_attempt = datetime.now(UTC) + timedelta(seconds=BASE_BACKOFF_S)
            repo.mark_deferred(delivery["id"], token, next_attempt)
            counts[DEFERRED] += 1
        elif outcome == PERMANENT or delivery["attempts"] >= MAX_ATTEMPTS:
            repo.mark_dead(delivery["id"], token, str(error))
            counts["dead"] += 1
        else:
            next_attempt = datetime.now(UTC) + timedelta(seconds=backoff_seconds(delivery["attempts"]))
            repo.mark_retry(delivery["id"], token, next_attempt, str(error))
            counts[RETRY] += 1
    return {"status": "ok", **counts}
