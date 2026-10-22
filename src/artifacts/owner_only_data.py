"""The one exemption from the live-data author and security-review gates.

A number pinned to Home from a chat answer is a ``viewer``-mode artifact that
holds no code at all: a fixed placeholder page and one read-only query, owned
by the person who asked. Nothing of the author's can see the rows, and the
query runs with that person's own data access, so the two gates that exist
for per-reader data handed to an author's JavaScript (the "Artifact live-data
authors" group, ``src/artifacts/viewer_authors.py``, and the version security
review, ``src/artifacts/code_review.py``) have nothing to protect.

:func:`owner_only_chat_live_data` is that exemption and the ONLY place it is
decided. It is evaluated live on every data read and on the switch to
``viewer`` mode, never cached or stored, so it ends by itself the moment any
condition stops holding:

- the artifact was created by the chat pin (``created_by_context.source``)
  by its current owner, and every version was published by that owner, not
  an agent: an ownership transfer or another person's edit ends it;
- it reaches nobody else: ``instance`` visibility, ``shared`` audience, no
  group or person grants, not final ("published"): sharing, a link, a
  published state end it;
- the version's document is byte-for-byte the placeholder page for its
  title, with no design system, content system, writing style or actions:
  adding a script or any HTML ends it (a whitelist, not a scan);
- the version's queries are exactly one, named ``value``, whose SQL hashes to
  the pinned ``query_key`` and returns at most two rows;
- ``viewer`` data mode, no remote tables.

After it ends the normal gates apply: the version waits for an approved
author and an approved security review, for everyone including the owner.
"""

from __future__ import annotations

import hashlib
import html
import re
from typing import Any

#: ``created_by_context.source`` of an artifact made by "Pin to Home".
CHAT_PIN_SOURCE = "chat_pin"

TITLE_MAX = 120
DEFAULT_TITLE = "Pinned number"


def clean_title(raw: Any) -> str:
    """A tile title: whitespace collapsed, control characters dropped, capped."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", raw if isinstance(raw, str) else "")
    text = " ".join(text.split())[:TITLE_MAX].strip()
    return text or DEFAULT_TITLE


def placeholder_html(title: str) -> str:
    """The whole document of a chat-pinned artifact. Static, script-free, no
    external reference; the title is the only variable part and is escaped."""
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


def owner_only_chat_live_data(artifact: dict, version: dict | None, *, data_mode: str | None = None) -> bool:
    """Whether ``version`` of ``artifact`` is an owner-only, script-free,
    chat-pinned live-data artifact, exempt from the author and review gates.

    ``data_mode`` overrides the stored mode, for the data-settings write that
    is about to switch the artifact to ``viewer``. ``version=None`` answers
    for the artifact-level conditions only (that same write, which has no
    stricter version to look at than the head's).
    """
    context = artifact.get("created_by_context")
    owner = artifact.get("owner_user_id")
    if not isinstance(context, dict) or context.get("source") != CHAT_PIN_SOURCE or not owner:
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
    if artifact.get("status") != "draft":
        return False
    if version is not None and not _version_is_placeholder(version, str(owner), str(context.get("query_key") or "")):
        return False
    return not _has_any_share(str(artifact["id"]))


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
    queries = manifest.get("queries") if isinstance(manifest, dict) else None
    if not isinstance(queries, list) or len(queries) != 1 or not isinstance(queries[0], dict):
        return False
    query = queries[0]
    sql = query.get("sql")
    max_rows = query.get("max_rows")
    if query.get("name") != "value" or not isinstance(sql, str) or query_key_of(sql) != query_key:
        return False
    if any(query.get(extra) for extra in ("metric", "pin", "certified_query", "params", "reader_filters")):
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
    "owner_only_chat_live_data",
    "placeholder_html",
    "query_key_of",
]
