
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_CATALOG_PATH = Path(__file__).with_name("mcp_catalog_data.json")

_VALID_AUTH_TYPES = ("none", "bearer", "oauth")
_VALID_TRANSPORTS = ("http", "sse")


def normalize_endpoint(url: str | None) -> str:
    if not url:
        return ""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    try:
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return ""
    if not host:
        return ""
    default_port = {"http": 80, "https": 443}[parts.scheme]
    netloc = host if port in (None, default_port) else f"{host}:{port}"
    path = parts.path.rstrip("/")
    query = f"?{parts.query}" if parts.query else ""
    return f"{parts.scheme.lower()}://{netloc}{path}{query}"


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
    if not str(entry["docs_url"]).startswith("https://"):
        raise ValueError(f"mcp catalog entry {entry['slug']!r} has a docs_url that is not https")
    if not normalize_endpoint(entry["endpoint"]):
        raise ValueError(f"mcp catalog entry {entry['slug']!r} has an unparseable endpoint {entry['endpoint']!r}")


@lru_cache(maxsize=1)
def load_catalog() -> list[dict[str, Any]]:
    raw = json.loads(_CATALOG_PATH.read_text())
    entries = raw["entries"] if isinstance(raw, dict) else raw
    slugs_seen: set[str] = set()
    for entry in entries:
        _validate_entry(entry)
        if entry["slug"] in slugs_seen:
            raise ValueError(f"duplicate mcp catalog slug: {entry['slug']!r}")
        slugs_seen.add(entry["slug"])
    return entries


def match_catalog_entry(url: str | None) -> dict[str, Any] | None:
    norm = normalize_endpoint(url)
    if not norm:
        return None
    for entry in load_catalog():
        if normalize_endpoint(entry["endpoint"]) == norm:
            return entry
    return None


def catalog_entry_by_slug(slug: str) -> dict[str, Any] | None:
    for entry in load_catalog():
        if entry["slug"] == slug:
            return entry
    return None


def catalog_family(entry: dict[str, Any] | None) -> str | None:
    if entry and str(entry.get("slug", "")).startswith("keboola-"):
        return "keboola"
    return None


def family_member_label(entry: dict[str, Any]) -> str:
    name = str(entry.get("name", "")).strip()
    if name.lower().startswith("keboola"):
        name = name[len("keboola") :].strip()
    if name.startswith("(") and name.endswith(")"):
        name = name[1:-1].strip()
    return name or str(entry.get("name", ""))


def readable_source_name(name: str) -> str:
    text = re.sub(r"[_-]+", " ", name or "").strip()
    return text[:1].upper() + text[1:]


def own_display_name(source: dict[str, Any]) -> str | None:
    from app.switches import switch_value

    own = str(source.get("display_name") or "").strip()
    return own if own and switch_value("mcp_display_names") else None


def source_display_name(source: dict[str, Any], entry: dict[str, Any] | None) -> str:
    own = own_display_name(source)
    if own:
        return own
    if entry:
        return str(entry["name"])
    return readable_source_name(str(source.get("name") or source.get("id") or ""))
