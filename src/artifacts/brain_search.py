from __future__ import annotations

from collections.abc import Mapping
from typing import Any

BRAIN_ORIGIN = "brain"
BRAIN_SEARCH_LIMIT = 5

_NARROWING = (
    "origin",
    "offset",
    "status",
    "tag",
    "keyword",
    "owner",
    "has_live_data",
    "agent",
    "made_by_agents",
    "watching",
    "report",
    "space",
    "is_space",
    "in_brain",
)


def brain_search_applies(params: Mapping[str, Any]) -> bool:
    if not params.get("q") or params.get("view", "all") not in ("all", "shared"):
        return False
    if params.get("in_brain") is not None:
        return False
    return not any(params.get(name) not in (None, 0, False, "") for name in _NARROWING)


def brain_search_params(params: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"q": params["q"], "origin": BRAIN_ORIGIN, "limit": BRAIN_SEARCH_LIMIT}
    if params.get("sort"):
        out["sort"] = params["sort"]
    return out


def brain_rows(status_code: int, body: Any) -> list[dict[str, Any]]:
    if status_code != 200 or not isinstance(body, Mapping) or not isinstance(body.get("data"), list):
        return []
    return [{**row, "origin": BRAIN_ORIGIN} for row in body["data"] if isinstance(row, Mapping)]
