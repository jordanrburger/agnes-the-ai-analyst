
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_CATALOG_PATH = Path(__file__).with_name("mcp_catalog_data.json")

_VALID_AUTH_TYPES = ("none", "bearer", "oauth")
_VALID_TRANSPORTS = ("http", "sse")

_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_PARAM_FIELDS = ("key", "label", "placeholder", "help")
_HOST_VALUE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}")
_PATH_VALUE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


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
    _validate_endpoint_params(entry)


def _validate_endpoint_params(entry: dict[str, Any]) -> None:
    slug = entry["slug"]
    params = entry.get("endpoint_params") or []
    keys: list[str] = []
    for param in params:
        if not isinstance(param, dict) or any(not isinstance(param.get(f), str) for f in _PARAM_FIELDS):
            raise ValueError(f"mcp catalog entry {slug!r} has an endpoint_params item without {list(_PARAM_FIELDS)}")
        if not param["key"] or not param["label"]:
            raise ValueError(f"mcp catalog entry {slug!r} has an endpoint_params item with an empty key or label")
        keys.append(param["key"])
    if len(set(keys)) != len(keys):
        raise ValueError(f"mcp catalog entry {slug!r} repeats an endpoint_params key")
    placeholders = _PLACEHOLDER_RE.findall(entry["endpoint"])
    if len(set(placeholders)) != len(placeholders) or set(placeholders) != set(keys):
        raise ValueError(
            f"mcp catalog entry {slug!r} endpoint placeholders {sorted(placeholders)} "
            f"do not match endpoint_params keys {sorted(keys)}"
        )


def _split_template(endpoint: str) -> tuple[str, str, str]:
    scheme, _, rest = endpoint.strip().partition("://")
    authority, slash, path = rest.partition("/")
    return scheme.lower(), authority, slash + path


def _template_regex(endpoint: str) -> re.Pattern[str]:
    scheme, authority, path = _split_template(endpoint)

    def render(text: str, value_class: str) -> str:
        out = []
        pos = 0
        for m in _PLACEHOLDER_RE.finditer(text):
            out.append(re.escape(text[pos : m.start()]))
            out.append(f"(?P<{m.group(1)}>{value_class}+)")
            pos = m.end()
        out.append(re.escape(text[pos:]))
        return "".join(out)

    host_pattern = render(authority.lower(), r"[a-z0-9-]")
    path_pattern = render(path.rstrip("/"), r"[A-Za-z0-9._-]")
    return re.compile(f"{re.escape(scheme)}://{host_pattern}{path_pattern}")


def endpoint_matches(entry: dict[str, Any], url: str | None) -> bool:
    norm = normalize_endpoint(url)
    if not norm:
        return False
    if not entry.get("endpoint_params"):
        return normalize_endpoint(entry["endpoint"]) == norm
    match = _template_regex(entry["endpoint"]).fullmatch(norm)
    return match is not None and not any(".." in value for value in match.groupdict().values())


def fill_endpoint(entry: dict[str, Any], values: dict[str, str]) -> str:
    params = entry.get("endpoint_params") or []
    endpoint = str(entry["endpoint"])
    _, authority, _ = _split_template(endpoint)
    host_keys = set(_PLACEHOLDER_RE.findall(authority))
    for param in params:
        key = param["key"]
        value = str(values.get(key) or "").strip()
        rule = _HOST_VALUE_RE if key in host_keys else _PATH_VALUE_RE
        if not rule.fullmatch(value) or ".." in value:
            raise ValueError(f"{param['label']} may contain only letters, digits, hyphens and, outside the host, dots or underscores")
        endpoint = endpoint.replace("{" + key + "}", value)
    return endpoint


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
    if not normalize_endpoint(url):
        return None
    for entry in load_catalog():
        if endpoint_matches(entry, url):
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


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", stripped.lower()).split())


def find_catalog_entry_by_text(text: str | None) -> dict[str, Any] | None:
    haystack = f" {_fold(text or '')} "
    if haystack.strip() == "":
        return None
    best: tuple[int, dict[str, Any]] | None = None
    for entry in load_catalog():
        for label in (entry["name"], str(entry["slug"]).replace("-", " ")):
            needle = _fold(label)
            if needle and f" {needle} " in haystack and (best is None or len(needle) > best[0]):
                best = (len(needle), entry)
    return best[1] if best else None
