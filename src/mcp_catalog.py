"""The one-click MCP catalog — popular remote MCP servers Agnes knows how to
pre-fill a connection for (issue #2828).

The data itself lives in ``src/mcp_catalog_data.json``, not here, so that
adding an entry is a one-line change to a data file rather than a code
change: name / slug / description / category / endpoint / transport /
auth_type / docs_url / icon. This module is the loader plus the two small
pieces of logic every consumer (the catalog endpoint, the connected-sources
list, the duplicate-detection banner) needs and must agree on:

* :func:`load_catalog` — read + validate the data file once, cached.
* :func:`normalize_endpoint` — the SAME url-normalization used both to match
  an existing ``mcp_sources`` row against a catalog entry ("already
  connected") and to group existing rows against EACH OTHER ("these two rows
  look like duplicates"). One function, so the two checks can never
  disagree about what counts as "the same endpoint".

Deliberately NOT a database table. A catalog entry is not admin data — no
instance customizes it, nothing here is a secret, and it ships with the
application image like ``config/brands/*.json`` does. Matching against a
live source is done by URL rather than a stored foreign key
(``mcp_sources.catalog_slug``) because the DuckDB app-state schema ladder is
frozen (see CLAUDE.md -> "Dual-backend discipline"): a new column on an
existing pair only lands in Postgres, which would make "already connected"
silently stop working on a DuckDB-backed instance. URL-matching needs no
schema change at all and works identically on both backends — see the PR
description's "Decisions to review" for the full tradeoff.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_CATALOG_PATH = Path(__file__).with_name("mcp_catalog_data.json")

_VALID_AUTH_TYPES = ("none", "bearer", "oauth")
_VALID_TRANSPORTS = ("http", "sse")

#: Icons ship locally under this static path (Simple Icons / official brand
#: marks, vendored at build time — never hotlinked at runtime). A slug with
#: no file here falls back to a generated monogram; see mcp_catalog_card.js.
ICON_STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "icons" / "mcp"


def normalize_endpoint(url: str | None) -> str:
    """Canonical form of an MCP endpoint URL for equality comparisons.

    Lowercases scheme + host, drops a default port, a trailing slash, and
    any query/fragment (several vendors' docs show the same endpoint with
    and without a trailing ``/``, e.g. GitHub's ``.../mcp`` vs ``.../mcp/``).
    Returns ``""`` for anything that isn't a plausible http(s) URL, which
    compares equal to no OTHER real endpoint — two blank/stdio rows are
    never reported as duplicates of each other by this function alone.
    """
    if not url:
        return ""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    host = parts.hostname or ""
    port = parts.port
    default_port = {"http": 80, "https": 443}[parts.scheme]
    netloc = host.lower() if port in (None, default_port) else f"{host.lower()}:{port}"
    path = parts.path.rstrip("/")
    return f"{parts.scheme.lower()}://{netloc}{path}"


def _validate_entry(entry: dict[str, Any]) -> None:
    missing = [
        k
        for k in ("name", "slug", "description", "category", "endpoint", "transport", "auth_type", "docs_url")
        if not entry.get(k)
    ]
    if missing:
        raise ValueError(f"mcp catalog entry {entry.get('slug') or entry.get('name')!r} missing {missing}")
    if entry["transport"] not in _VALID_TRANSPORTS:
        raise ValueError(f"mcp catalog entry {entry['slug']!r} has unsupported transport {entry['transport']!r}")
    if entry["auth_type"] not in _VALID_AUTH_TYPES:
        raise ValueError(f"mcp catalog entry {entry['slug']!r} has unsupported auth_type {entry['auth_type']!r}")
    if not normalize_endpoint(entry["endpoint"]):
        raise ValueError(f"mcp catalog entry {entry['slug']!r} has an unparseable endpoint {entry['endpoint']!r}")


@lru_cache(maxsize=1)
def load_catalog() -> list[dict[str, Any]]:
    """The full catalog, in file order. Cached — this is static, versioned
    data that changes only on a deploy, never at runtime."""
    raw = json.loads(_CATALOG_PATH.read_text())
    entries = raw["entries"] if isinstance(raw, dict) else raw
    slugs_seen: set[str] = set()
    for entry in entries:
        _validate_entry(entry)
        if entry["slug"] in slugs_seen:
            raise ValueError(f"duplicate mcp catalog slug: {entry['slug']!r}")
        slugs_seen.add(entry["slug"])
    return entries


def icon_path_for(slug: str) -> Path | None:
    """Local SVG path for ``slug``, or ``None`` when no icon is vendored (the
    frontend falls back to a generated monogram in that case)."""
    candidate = ICON_STATIC_DIR / f"{slug}.svg"
    return candidate if candidate.is_file() else None


def find_by_slug(slug: str) -> dict[str, Any] | None:
    for entry in load_catalog():
        if entry["slug"] == slug:
            return entry
    return None


def match_catalog_entry(url: str | None) -> dict[str, Any] | None:
    """The catalog entry whose endpoint matches ``url``, or ``None``.

    Used to recognize an EXISTING, manually-registered ``mcp_sources`` row
    (e.g. one of the pre-existing "Github" / "github" duplicates) as "this is
    actually the GitHub catalog entry" for icon + connected-state display,
    without requiring the row to have been created through the catalog flow.
    """
    norm = normalize_endpoint(url)
    if not norm:
        return None
    for entry in load_catalog():
        if normalize_endpoint(entry["endpoint"]) == norm:
            return entry
    return None
