from __future__ import annotations

from pathlib import Path

from cli.lib.private_list import read_all_private
from cli.lib.upload_log import mark_private_sent, read_private_sent

PRIVATE_CAPABILITY = "session-private"

REMOVED = "removed"
RECORDED = "recorded"
FOREIGN = "foreign"
UNSUPPORTED = "unsupported"
FAILED = "failed"


def server_supports_private() -> bool:
    from cli.lib.server_features import cached_server_features, refresh_server_features

    return PRIVATE_CAPABILITY in cached_server_features() or PRIVATE_CAPABILITY in refresh_server_features()


def pending_private(workspace: Path) -> list[str]:
    return sorted(read_all_private(workspace) - read_private_sent(workspace))


def _record_sent(workspace: Path | None, session_id: str) -> None:
    if workspace is not None:
        mark_private_sent(workspace, session_id)


def send_private(workspace: Path | None, session_id: str) -> str:
    from cli.client import api_put

    try:
        resp = api_put(f"/api/upload/private-sessions/{session_id}")
    except Exception:  # noqa: BLE001
        return FAILED
    if resp.status_code == 405:
        return UNSUPPORTED
    if resp.status_code in (404, 501):
        _record_sent(workspace, session_id)
        return FOREIGN if resp.status_code == 404 else RECORDED
    if resp.status_code != 200:
        return FAILED
    try:
        body = resp.json()
        failed = bool(body.get("failed"))
        removed = int((body.get("removed") or {}).get("sessions") or 0)
    except (ValueError, AttributeError, TypeError):
        failed, removed = False, 0
    if failed:
        return FAILED
    _record_sent(workspace, session_id)
    return REMOVED if removed else RECORDED
