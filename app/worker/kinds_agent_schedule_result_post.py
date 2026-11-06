from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.worker.registry import Deferred


def run_agent_schedule_result_post(payload: dict) -> dict | Deferred:
    from app.chat.scheduled_results import legacy_result_delivery_enabled, post_scheduled_result
    from src.repositories.agent_conversations_pg import ScheduledResultPaused

    run_id = payload.get("run_id")
    if set(payload) != {"run_id"} or not isinstance(run_id, str) or not run_id or len(run_id) > 128:
        raise ValueError("scheduled_result_payload_invalid")
    if not legacy_result_delivery_enabled():
        return Deferred(datetime.now(UTC) + timedelta(minutes=5))
    try:
        result = post_scheduled_result(run_id)
    except ScheduledResultPaused:
        return Deferred(datetime.now(UTC) + timedelta(minutes=5))
    return {"status": "posted", "run_id": run_id, "message_id": result.message_id, "replayed": result.replayed}
