from __future__ import annotations

from typing import Any
from urllib.parse import quote

from client import Api, ApiError

COPIES = "/api/artifacts/working-copies"
TEXT_ALREADY_CHANGED = "text_not_found"


def mine(api: Api) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor = ""
    while True:
        page = api.get(f"{COPIES}?limit=100{cursor}")
        rows.extend(page["data"])
        if not page["has_more"]:
            return rows
        cursor = f"&cursor={quote(page['next_cursor'])}"


def _save(api: Api, copy: dict[str, Any], markdown: str) -> None:
    api.put(
        f"{COPIES}/{copy['id']}",
        {"markdown": markdown, "title": copy["title"], "expected_revision": copy["revision"]},
    )


def draft(api: Api, spec: dict[str, Any], copies: list[dict[str, Any]]) -> bool:
    if any(c["artifact_id"] is None and not c["access_lost"] and c["title"] == spec["title"] for c in copies):
        return False
    made = api.post(COPIES, {"title": spec["title"], "mode": "document"})
    _save(api, made, spec["markdown"])
    return True


def markdown_changes(api: Api, artifact_id: str, spec: dict[str, Any]) -> bool:
    copy = api.post(COPIES, {"artifact_id": artifact_id})
    if spec["new"] in copy["markdown"]:
        return False
    if spec["old"] not in copy["markdown"]:
        raise RuntimeError(f"unpublished: {spec['old']!r} is not in the Markdown of {spec['artifact']}")
    _save(api, copy, copy["markdown"].replace(spec["old"], spec["new"], 1))
    return True


def html_changes(api: Api, artifact_id: str, spec: dict[str, Any]) -> bool:
    try:
        api.get(f"/api/artifacts/{artifact_id}/working-copy")
        return False
    except ApiError as exc:
        if exc.status != 404:
            raise
    head = max(v["number"] for v in api.get(f"/api/artifacts/{artifact_id}/versions")["data"])
    try:
        api.post(
            f"/api/artifacts/{artifact_id}/edits",
            {
                "to": "working_copy",
                "base_version": head,
                "idempotency_key": f"demo-unpublished-{spec['artifact']}-v{head}",
                "ops": [{"op": "replace_text", "old": spec["old"], "new": spec["new"]}],
            },
        )
    except ApiError as exc:
        if exc.status != 409 or TEXT_ALREADY_CHANGED not in str(exc):
            raise
        return False
    return True


def seed(api: Api, world: dict[str, Any], artifact_ids: dict[str, str]) -> int:
    copies = mine(api)
    kinds = {artifact["key"]: artifact["kind"] for artifact in world["artifacts"]}
    made = 0
    for spec in world["unpublished"]:
        if spec["kind"] == "draft":
            made += draft(api, spec, copies)
        elif kinds[spec["artifact"]] == "html":
            made += html_changes(api, artifact_ids[spec["artifact"]], spec)
        else:
            made += markdown_changes(api, artifact_ids[spec["artifact"]], spec)
    return made
