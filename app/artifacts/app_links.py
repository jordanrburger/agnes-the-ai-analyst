from __future__ import annotations

import re
from typing import Any

from app.artifacts.viewer_links import STAY
from src.artifacts.utm import UTM_PARAMS
from src.push.config import apns_config

ASSOCIATION_PATH = "/.well-known/apple-app-site-association"
CACHE_CONTROL = "public, max-age=300"

_TEAM_ID_RE = re.compile(r"[A-Z0-9]{10}")
_BUNDLE_ID_RE = re.compile(r"(?=.{3,155}\Z)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")

BROWSER_QUERIES: tuple[str, ...] = (f"*{STAY}=*", "*utm_*")

BROWSER_QUERY_KEYS: tuple[str, ...] = (
    STAY,
    *UTM_PARAMS,
    "utm_id",
    "c",
    "latest",
    "next",
    "raw",
    "refresh",
    "representation",
    "t",
)

BROWSER_PATHS: tuple[str, ...] = (
    "/p/*/actions/*",
    "/p/*/assets/*",
    "/p/*/comments",
    "/p/*/comments/*",
    "/p/*/cover.*",
    "/p/*/data",
    "/p/*/data/*",
    "/p/*/diff/*",
    "/p/*/drafts",
    "/p/*/drafts/*",
    "/p/*/embed",
    "/p/*/export/*",
    "/p/*/fetch-progress",
    "/p/*/guest",
    "/p/*/guest/*",
    "/p/*/head",
    "/p/*/live",
    "/p/*/map",
    "/p/*/meta",
    "/p/*/numbers",
    "/p/*/pages",
    "/p/*/prepared",
    "/p/*/prepared/*",
    "/p/*/presence/*",
    "/p/*/raw",
    "/p/*/receipts/*",
    "/p/*/respond",
    "/p/*/review/frame",
    "/p/*/sheet.xlsx",
    "/p/*/signin",
    "/p/*/source",
    "/p/*/unlock",
    "/p/*/versions",
    "/p/confluence/*",
)


def app_id() -> str | None:
    config = apns_config()
    if not _TEAM_ID_RE.fullmatch(config.team_id) or not _BUNDLE_ID_RE.fullmatch(config.topic):
        return None
    return f"{config.team_id}.{config.topic}"


def association() -> dict[str, Any] | None:
    identifier = app_id()
    if identifier is None:
        return None
    paths = [*BROWSER_PATHS, *(f"{path}/" for path in BROWSER_PATHS if not path.endswith("*"))]
    components: list[dict[str, Any]] = [{"/": path, "exclude": True} for path in paths]
    components += [{"/": "/p/*", "?": query, "exclude": True} for query in BROWSER_QUERIES]
    components += [{"/": "/p/*", "?": {key: "?*"}, "exclude": True} for key in BROWSER_QUERY_KEYS]
    components.append({"/": "/p/*"})
    return {"applinks": {"details": [{"appIDs": [identifier], "components": components}]}}
