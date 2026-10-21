from __future__ import annotations

from pathlib import Path

from cli.lib.removal_outcome import (
    FAILED,
    NOT_SUPPORTED,
    REPORTED_FAILURE,
    UNSUPPORTED,
    Outcome,
    refused,
    request_failure,
)
from cli.lib.upload_log import mark_retracted, read_uploaded, retracted_upload_counts, upload_counts

RETRACT_CAPABILITY = "session-retract"

RETRACTED = "retracted"


def uploaded_keys_for(workspace: Path, session_id: str) -> list[str]:
    from cli.clients import client_ids

    own = {session_id, *(f"{cid}-{session_id}" for cid in client_ids())}
    return sorted(key for key in read_uploaded(workspace) if key in own)


def pending_keys_for(workspace: Path, session_id: str) -> list[str]:
    uploads = upload_counts(workspace)
    removed = retracted_upload_counts(workspace)
    return [key for key in uploaded_keys_for(workspace, session_id) if uploads.get(key, 0) > removed.get(key, 0)]


def server_supports_retract() -> bool:
    from cli.lib.server_features import cached_server_features, refresh_server_features

    return RETRACT_CAPABILITY in cached_server_features() or RETRACT_CAPABILITY in refresh_server_features()


def retract_uploaded(workspace: Path, key: str) -> Outcome:
    from cli.client import api_delete

    uploads_seen = upload_counts(workspace).get(key, 0)
    try:
        resp = api_delete(f"/api/upload/sessions/{key}.jsonl")
    except Exception as exc:  # noqa: BLE001
        return request_failure(exc)
    if resp.status_code in (404, 405):
        return Outcome(UNSUPPORTED, NOT_SUPPORTED)
    if resp.status_code != 200:
        return refused(resp.status_code)
    try:
        failed = resp.json().get("failed")
    except ValueError:
        failed = None
    if failed:
        return Outcome(FAILED, REPORTED_FAILURE)
    mark_retracted(workspace, key, uploads_seen)
    return Outcome(RETRACTED)
