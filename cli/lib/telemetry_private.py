from __future__ import annotations

from pathlib import Path

from cli.lib.private_list import read_all_private
from cli.lib.removal_outcome import (
    FAILED,
    NOT_SUPPORTED,
    REPORTED_FAILURE,
    UNSUPPORTED,
    Outcome,
    refused,
    request_failure,
)
from cli.lib.upload_log import mark_private_sent, read_private_sent

PRIVATE_CAPABILITY = "session-private"

REMOVED = "removed"
RECORDED = "recorded"
FOREIGN = "foreign"


def server_supports_private() -> bool:
    from cli.lib.server_features import cached_server_features, refresh_server_features

    return PRIVATE_CAPABILITY in cached_server_features() or PRIVATE_CAPABILITY in refresh_server_features()


def pending_private(workspace: Path) -> list[str]:
    return sorted(read_all_private(workspace) - read_private_sent(workspace))


def send_private(workspace: Path, session_id: str) -> Outcome:
    from cli.client import api_put

    try:
        resp = api_put(f"/api/upload/private-sessions/{session_id}")
    except Exception as exc:  # noqa: BLE001
        return request_failure(exc)
    if resp.status_code == 405:
        return Outcome(UNSUPPORTED, NOT_SUPPORTED)
    if resp.status_code in (404, 501):
        mark_private_sent(workspace, session_id)
        return Outcome(FOREIGN if resp.status_code == 404 else RECORDED)
    if resp.status_code != 200:
        return refused(resp.status_code)
    try:
        body = resp.json()
        failed = bool(body.get("failed"))
        removed = int((body.get("removed") or {}).get("sessions") or 0)
    except (ValueError, AttributeError, TypeError):
        failed, removed = False, 0
    if failed:
        return Outcome(FAILED, REPORTED_FAILURE)
    mark_private_sent(workspace, session_id)
    return Outcome(REMOVED if removed else RECORDED)
