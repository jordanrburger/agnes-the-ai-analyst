from __future__ import annotations

from pathlib import Path

from cli.lib.upload_log import last_retracted_at, last_uploaded_at, mark_retracted, read_uploaded

RETRACT_CAPABILITY = "session-retract"

RETRACTED = "retracted"
UNSUPPORTED = "unsupported"
FAILED = "failed"


def uploaded_keys_for(workspace: Path, session_id: str) -> list[str]:
    from cli.clients import client_ids

    own = {session_id, *(f"{cid}-{session_id}" for cid in client_ids())}
    return sorted(key for key in read_uploaded(workspace) if key in own)


def pending_keys_for(workspace: Path, session_id: str) -> list[str]:
    uploaded = last_uploaded_at(workspace)
    retracted = last_retracted_at(workspace)
    return [
        key
        for key in uploaded_keys_for(workspace, session_id)
        if key not in retracted or uploaded.get(key, "") > retracted[key]
    ]


def server_supports_retract() -> bool:
    from cli.lib.server_features import cached_server_features, refresh_server_features

    return RETRACT_CAPABILITY in cached_server_features() or RETRACT_CAPABILITY in refresh_server_features()


def retract_uploaded(workspace: Path, key: str) -> str:
    from cli.client import api_delete

    try:
        resp = api_delete(f"/api/upload/sessions/{key}.jsonl")
    except Exception:  # noqa: BLE001
        return FAILED
    if resp.status_code in (404, 405):
        return UNSUPPORTED
    if resp.status_code != 200:
        return FAILED
    try:
        failed = resp.json().get("failed")
    except ValueError:
        failed = None
    if failed:
        return FAILED
    mark_retracted(workspace, key)
    return RETRACTED
