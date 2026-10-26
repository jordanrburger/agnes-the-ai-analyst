from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

HEADLINES = {
    "succeeded": "finished",
    "failed": "did not run",
    "unknown": "needs a check: the outcome is not confirmed",
    "cancelled": "was cancelled",
}


def run_page(artifact_id: str, action_id: str, run_id: str) -> str:
    return f"/artifacts/{artifact_id}/actions/{action_id}?run={run_id}"


def _label(run: dict[str, Any]) -> str:
    from src.repositories import artifacts_repo

    version = artifacts_repo().get_version(run["artifact_id"], int(run["version_number"])) or {}
    for action in version.get("actions") or []:
        if action.get("id") == run["action_id"]:
            return str(action.get("label") or run["action_id"])
    return str(run["action_id"])


def announce(run: dict[str, Any]) -> None:
    try:
        _announce(run)
    except Exception:
        logger.warning("report action: could not notify the reader of run %s", run.get("id"), exc_info=True)


def _announce(run: dict[str, Any]) -> None:
    from app.notifications import publish_notification

    status = str(run["status"])
    if status not in HEADLINES or not run.get("reader_user_id"):
        return
    publish_notification(
        str(run["reader_user_id"]),
        {
            "kind": "report_action_outcome",
            "title": f"{_label(run)} {HEADLINES[status]}",
            "event_key": f"report_action_outcome:{run['id']}:{status}",
            "url": run_page(run["artifact_id"], run["action_id"], run["id"]),
            "target_type": "artifact",
            "target_id": run["artifact_id"],
        },
    )
