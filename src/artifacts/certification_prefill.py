from __future__ import annotations

from typing import Any


def resolve(
    artifact: dict,
    user: Any,
    *,
    version: int | None,
    query_name: str | None,
    result_id: str | None,
    http_request: Any = None,
) -> dict[str, Any]:
    from src.artifacts.audience import reader_open
    from src.artifacts.filtered_runs import FilteredRuns
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service
    from src.repositories import artifacts_repo

    version_number = None
    stale = False
    if version is not None:
        if artifacts_repo().get_version(artifact["id"], version) is not None:
            version_number = version
        else:
            stale = True

    query = None
    owned_name = None
    if (artifact.get("data_mode") or "none") != "none" and not stale:
        live = attribute(live_data_service(), "numbers_page")
        manifest = live.manifest({**artifact, "head_version": version_number or artifact.get("head_version")})
        if query_name:
            query = manifest.get(query_name)
        if result_id:
            held = artifact.get("data_mode") == "viewer" and live.viewer_inspection_hold(artifact, user, http_request)
            held = held or reader_open(artifact, reader=user) is False
            owned_name = None
            if not held:
                owned_name = FilteredRuns(live).owned_query_name(
                    artifact, result_id, user
                ) or live.owned_viewer_result_query(artifact, result_id, user, http_request)
            found = manifest.get(owned_name) if owned_name else None
            if found is None or (query is not None and found.name != query.name):
                owned_name = None
            elif query is None:
                query = found
    return {
        "artifact_id": artifact["id"],
        "artifact_title": str(artifact.get("title") or ""),
        "version_number": version_number,
        "query_name": query.name if query is not None else None,
        "result_id": result_id if owned_name is not None else None,
        "query": query,
    }
