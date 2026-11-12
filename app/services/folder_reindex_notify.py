from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from connectors.sharepoint.folder_reindex import FOLDER_REINDEX_JOB_KIND, ReindexFailure

logger = logging.getLogger(__name__)

FOLDER_REINDEX_NOTIFICATION_KIND = "folder_reindex"

_FAILURE_TEXT: dict[ReindexFailure | None, str] = {
    ReindexFailure.FOLDER_MOVED: "The folder moved in SharePoint. Search for its new path and reindex it again.",
    ReindexFailure.DESTINATIONS_CHANGED: "The folder's permissions changed. Open it again and reindex it.",
    ReindexFailure.ACCESS_REVOKED: "You can no longer read everything this folder feeds.",
    ReindexFailure.SCOPE_GONE: "This folder is no longer synced from SharePoint.",
    None: "The reindex did not finish. Try again, or tell an admin if it keeps failing.",
}


def _counts_text(result: dict[str, Any]) -> str:
    return (
        f"{result.get('files_indexed', 0)} new or changed, {result.get('files_removed', 0)} removed, "
        f"{result.get('files_unchanged', 0)} unchanged, {result.get('files_failed', 0)} failed."
    )


def _title(folder: str, result: dict[str, Any] | None) -> str:
    if result is None:
        return f"Reindexing “{folder}” failed"
    failed = int(result.get("files_failed") or 0)
    if failed:
        return f"Folder “{folder}” reindexed, {failed} file(s) could not be read"
    return f"Folder “{folder}” is up to date"


def _anonymous_title(result: dict[str, Any] | None) -> str:
    if result is None:
        return "Folder reindex failed"
    if int(result.get("files_failed") or 0):
        return "Folder reindex finished, some files could not be read"
    return "Folder reindex finished"


def _failure_of(error: str) -> ReindexFailure | None:
    return ReindexFailure(error) if error in {failure.value for failure in ReindexFailure} else None


def notify_folder_reindex_job(job_id: str, kind: str, *, result: dict[str, Any] | None, error: str | None) -> None:
    if kind != FOLDER_REINDEX_JOB_KIND:
        return
    try:
        from src.repositories import jobs_repo

        payload = (jobs_repo().get(job_id) or {}).get("payload_json")
    except Exception:
        logger.warning("could not read folder reindex job %s to notify about it (non-fatal)", job_id, exc_info=True)
        return
    if not isinstance(payload, dict) or not payload.get("notify_user_id"):
        return
    if error is None:
        notify_folder_reindex_finished(payload, result=result or {}, failure=None)
    else:
        notify_folder_reindex_finished(payload, result=None, failure=_failure_of(error))


def notify_folder_reindex_finished(
    payload: dict[str, Any], *, result: dict[str, Any] | None, failure: ReindexFailure | None
) -> None:
    try:
        from app.notifications import publish_notification
        from connectors.sharepoint.folder_reindex import read_scope_for_job
        from src.repositories import file_corpora_repo

        user_id = str(payload["notify_user_id"])
        scope = read_scope_for_job(payload)
        if scope is None:
            return
        projection = scope.folder_result_projection(payload, result)
        counts = projection["counts"]
        body = _counts_text(counts) if counts is not None else _FAILURE_TEXT[failure]
        if projection.get("permission_check") == "waiting":
            body += " New and changed files appear after a permission check."
        collection = file_corpora_repo().get(str(payload["collection_id"])) or {}
        url = f"/library/{quote(str(collection.get('slug') or ''))}"
        if "path" in projection:
            url += f"?q={quote(projection['path'])}"
            title = _title(projection["path"], counts)
        else:
            title = _anonymous_title(counts)
        publish_notification(
            user_id,
            {
                "kind": FOLDER_REINDEX_NOTIFICATION_KIND,
                "title": title,
                "body": body,
                "url": url,
                "event_key": f"folder_reindex:{payload['folder_item_id']}:{datetime.now(UTC).isoformat()}",
                "target_type": "collection",
                "target_id": str(payload["collection_id"]),
            },
        )
    except Exception:
        logger.warning("could not notify about a folder reindex (non-fatal)", exc_info=True)
