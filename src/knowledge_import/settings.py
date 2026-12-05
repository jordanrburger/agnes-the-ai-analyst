from __future__ import annotations

import re
from urllib.parse import urlsplit

SECRET_NAME = "confluence_import/client_secret"
CALLBACK_PATH = "/api/knowledge-imports/confluence/callback"
CONNECTION = "knowledge_import_confluence"

_SITE_HOST = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net$")

DEFAULT_CREDENTIAL_MAX_AGE_DAYS = 14
DEFAULT_RETENTION_DAYS = 90


def _text(*keys: str) -> str:
    from app.instance_config import get_value

    value = get_value(*keys, default="")
    return value.strip() if isinstance(value, str) else ""


def _days(keys: tuple[str, ...], default: int) -> int:
    from app.instance_config import get_value

    value = get_value(*keys, default=default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return default
    return value


def client_id() -> str:
    return _text("knowledge_import", "confluence", "client_id")


def client_secret() -> str | None:
    from src.repositories import system_secrets_repo

    return system_secrets_repo().get(SECRET_NAME) or None


def allowed_site() -> str:
    host = _text("knowledge_import", "confluence", "allowed_site").lower()
    return host if _SITE_HOST.fullmatch(host) else ""


def credential_max_age_days() -> int:
    return _days(("knowledge_import", "credential_max_age_days"), DEFAULT_CREDENTIAL_MAX_AGE_DAYS)


def retention_days() -> int:
    return _days(("knowledge_import", "retention_days"), DEFAULT_RETENTION_DAYS)


def redirect_uri() -> str | None:
    from app.instance_config import get_public_url

    base = get_public_url()
    return f"{base}{CALLBACK_PATH}" if base else None


def site_host(value: str) -> str | None:
    text = value.strip()
    if "://" not in text:
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or port is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or not _SITE_HOST.fullmatch(host)
    ):
        return None
    return host


def status() -> dict[str, bool]:
    return {
        "allowed_site_set": bool(allowed_site()),
        "client_id_set": bool(client_id()),
        "client_secret_set": bool(client_secret()),
        "public_url_set": redirect_uri() is not None,
    }


DEFAULT_MAX_ITEMS = 250000
DEFAULT_INVENTORY_BUDGET_HOURS = 12
DEFAULT_RUN_BUDGET_HOURS = 24
MAX_REVIEW_PATTERNS = 50
MAX_PATTERN_CHARS = 100


def max_items() -> int:
    return _days(("knowledge_import", "max_items"), DEFAULT_MAX_ITEMS)


def inventory_budget_hours() -> int:
    return _days(("knowledge_import", "inventory_budget_hours"), DEFAULT_INVENTORY_BUDGET_HOURS)


def run_budget_hours() -> int:
    return _days(("knowledge_import", "run_budget_hours"), DEFAULT_RUN_BUDGET_HOURS)


DEFAULT_IMPORT_CONCURRENCY = 4
MAX_IMPORT_CONCURRENCY = 16


def import_concurrency() -> int:
    return min(_days(("knowledge_import", "concurrency"), DEFAULT_IMPORT_CONCURRENCY), MAX_IMPORT_CONCURRENCY)


DEFAULT_PAGE_TREE_MAX_NODES = 150


def page_tree_max_nodes() -> int:
    return _days(("knowledge_import", "page_tree_max_nodes"), DEFAULT_PAGE_TREE_MAX_NODES)


DEFAULT_ARTIFACT_MAX_PAGES = 100
DEFAULT_SPACE_MAX_DEPTH = 3


def artifact_max_pages() -> int:
    return _days(("knowledge_import", "artifact_max_pages"), DEFAULT_ARTIFACT_MAX_PAGES)


def space_max_depth() -> int:
    return _days(("knowledge_import", "space_max_depth"), DEFAULT_SPACE_MAX_DEPTH)


def review_group_patterns() -> list[str]:
    from app.instance_config import get_value

    value = get_value("knowledge_import", "review_group_patterns", default=None)
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for entry in value:
        if isinstance(entry, str) and entry.strip():
            out.append(entry.strip().lower()[:MAX_PATTERN_CHARS])
        if len(out) >= MAX_REVIEW_PATTERNS:
            break
    return out
