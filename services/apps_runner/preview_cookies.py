from __future__ import annotations

import re
from typing import Any

APP_SHOT_COOKIE = "__Host-agnes_app_shot"
MAX_COOKIES = 1
_VALUE_RE = re.compile(r"[A-Za-z0-9._-]{16,256}")
_FIELDS = frozenset({"name", "value", "domain", "path", "secure", "http_only", "same_site"})


class BadCookies(ValueError):
    pass


def validate_cookies(raw: Any, *, scheme: str, host: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_COOKIES:
        raise BadCookies("cookies")
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or set(item) != _FIELDS:
            raise BadCookies("fields")
        value = item["value"]
        if (
            item["name"] != APP_SHOT_COOKIE
            or not isinstance(value, str)
            or not _VALUE_RE.fullmatch(value)
            or not isinstance(item["domain"], str)
            or not host
            or item["domain"] != host
            or scheme != "https"
            or item["path"] != "/"
            or item["secure"] is not True
            or item["http_only"] is not True
            or item["same_site"] != "Strict"
        ):
            raise BadCookies("cookie")
        out.append(
            {
                "name": APP_SHOT_COOKIE,
                "value": value,
                "domain": host,
                "path": "/",
                "secure": True,
                "http_only": True,
                "same_site": "Strict",
            }
        )
    return out


def cookie_spec(token: str, host: str) -> dict[str, Any]:
    return {
        "name": APP_SHOT_COOKIE,
        "value": token,
        "domain": host,
        "path": "/",
        "secure": True,
        "http_only": True,
        "same_site": "Strict",
    }
