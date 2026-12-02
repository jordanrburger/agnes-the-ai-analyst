from __future__ import annotations

import hashlib
import html
import re
from typing import Any

CHAT_PIN_SOURCE = "chat_pin"

TITLE_MAX = 120
DEFAULT_TITLE = "Pinned number"


def clean_title(raw: Any) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", raw if isinstance(raw, str) else "")
    text = " ".join(text.split())[:TITLE_MAX].strip()
    return text or DEFAULT_TITLE


def placeholder_html(title: str) -> str:
    safe = html.escape(title, quote=True)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{safe}</title></head>"
        f"<body><h1>{safe}</h1>"
        "<p>A number pinned to Home from a chat. It shows on the Home page of the person who "
        "pinned it, calculated from the data that person can access.</p></body></html>"
    )


def placeholder_sha256(title: str) -> str:
    return hashlib.sha256(placeholder_html(title).encode("utf-8")).hexdigest()


def context_for(owner_user_id: str, query_key: str) -> dict[str, str]:
    return {"source": CHAT_PIN_SOURCE, "user_id": str(owner_user_id), "query_key": query_key}


def is_chat_pin(artifact: dict) -> bool:
    context = artifact.get("created_by_context")
    return isinstance(context, dict) and context.get("source") == CHAT_PIN_SOURCE


def owner_only_chat_live_data(artifact: dict, version: dict | None, *, data_mode: str | None = None) -> bool:
    from app.instance_config import get_home_dashboard_enabled

    context = artifact.get("created_by_context")
    owner = artifact.get("owner_user_id")
    if not isinstance(context, dict) or context.get("source") != CHAT_PIN_SOURCE or not owner:
        return False
    if not get_home_dashboard_enabled():
        return False
    if str(context.get("user_id") or "") != str(owner):
        return False
    mode = data_mode if data_mode is not None else (artifact.get("data_mode") or "none")
    if mode != "viewer" or artifact.get("remote_allowed") or artifact.get("public_snapshot_allowed"):
        return False
    if artifact.get("created_by_agent_id"):
        return False
    if artifact.get("visibility") != "instance" or artifact.get("instance_audience") != "shared":
        return False
    if _stored_status(artifact) != "draft":
        return False
    if version is None or not _version_is_placeholder(version, str(owner), str(context.get("query_key") or "")):
        return False
    return not _has_any_share(str(artifact["id"]))


def _stored_status(artifact: dict) -> Any:
    status = artifact.get("status")
    if status is not None or not artifact.get("id"):
        return status
    from src.repositories import artifacts_repo

    stored = artifacts_repo().get(str(artifact["id"]))
    return None if stored is None else stored.get("status")


def query_key_of(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()[:32]


def _version_runs_only_the_pinned_query(version: dict, query_key: str) -> bool:
    key = version.get("queries_key")
    if not key or not query_key:
        return False
    try:
        import json

        from src.artifacts.store import artifacts_object_store

        raw = artifacts_object_store().get_bytes(key)
        manifest = json.loads(raw) if raw else None
    except (OSError, ValueError, RuntimeError):
        return False
    if not isinstance(manifest, dict) or "fetches" in manifest:
        return False
    queries = manifest.get("queries")
    if not isinstance(queries, list) or len(queries) != 1 or not isinstance(queries[0], dict):
        return False
    query = queries[0]
    sql = query.get("sql")
    max_rows = query.get("max_rows")
    if query.get("name") != "value" or not isinstance(sql, str) or query_key_of(sql) != query_key:
        return False
    if any(query.get(extra) for extra in ("metric", "pin", "certified_query", "params", "reader_filters", "over")):
        return False
    return isinstance(max_rows, int) and not isinstance(max_rows, bool) and 0 < max_rows <= 2


def _version_is_placeholder(version: dict, owner: str, query_key: str = "") -> bool:
    if str(version.get("author_user_id") or "") != owner or version.get("author_agent_id"):
        return False
    if version.get("design_system_ref") or version.get("content_system_ref") or version.get("writing_style_ref"):
        return False
    if version.get("actions"):
        return False
    title = version.get("title")
    sha = version.get("html_sha256")
    if not (isinstance(title, str) and bool(sha) and sha == placeholder_sha256(title)):
        return False
    return _version_runs_only_the_pinned_query(version, query_key)


def _has_any_share(artifact_id: str) -> bool:
    from src.repositories import artifacts_repo

    return bool(artifacts_repo().has_any_share(artifact_id))


__all__ = [
    "CHAT_PIN_SOURCE",
    "clean_title",
    "context_for",
    "is_chat_pin",
    "owner_only_chat_live_data",
    "placeholder_html",
    "query_key_of",
]
