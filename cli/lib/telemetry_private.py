from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from cli.lib.private_list import read_all_private
from cli.lib.removal_outcome import FAILED, REPORTED_FAILURE, Outcome, refused, request_failure
from cli.lib.upload_log import mark_private_failed, mark_private_sent, read_private_failures, read_private_sent

PRIVATE_CAPABILITY = "session-private"

REMOVED = "removed"
RECORDED = "recorded"
FOREIGN = "foreign"
NOT_ERASED = "not-erased"

REPORTED_FAILURE_RETRY_DELAYS = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=15),
    timedelta(hours=1),
)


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
        return Outcome(NOT_ERASED)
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
        mark_private_failed(workspace, session_id)
        return Outcome(FAILED, REPORTED_FAILURE)
    mark_private_sent(workspace, session_id)
    return Outcome(REMOVED if removed else RECORDED)


def next_private_attempt(workspace: Path, session_id: str, now: datetime) -> datetime | None:
    failures = read_private_failures(workspace, session_id)
    if not failures or max(failures) > now:
        return None
    delay = REPORTED_FAILURE_RETRY_DELAYS[min(len(failures), len(REPORTED_FAILURE_RETRY_DELAYS)) - 1]
    return max(failures) + delay


def send_private_when_due(workspace: Path, session_id: str) -> Outcome:
    now = datetime.now(UTC)
    due = next_private_attempt(workspace, session_id, now)
    if due is not None and now < due:
        return Outcome(FAILED, f"{REPORTED_FAILURE}; next attempt after {due.strftime('%Y-%m-%d %H:%M:%S')} UTC")
    return send_private(workspace, session_id)
