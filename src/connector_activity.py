from __future__ import annotations

import functools
import ipaddress
from collections import defaultdict
from datetime import date, datetime
from typing import Any

CONNECTOR_CLIENTS = frozenset({"claude_ai", "claude_desktop"})


@functools.lru_cache(maxsize=65536)
def is_public_address(value: str | None) -> bool:
    if not value:
        return False
    try:
        return ipaddress.ip_address(value.strip()).is_global
    except ValueError:
        return False


def is_connector_call(client_ip: str | None, client: str | None) -> bool:
    return client in CONNECTOR_CLIENTS or is_public_address(client_ip)


def connector_calls(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    totals: dict[tuple[date, str], int] = defaultdict(int)
    last: dict[tuple[date, str], datetime | None] = {}
    for group in groups:
        if is_connector_call(group["client_ip"], group["client"]):
            key = (group["day"], group["user_id"])
            totals[key] += group["calls"]
            seen = group.get("last_at")
            if seen is not None and (last.get(key) is None or seen > last[key]):
                last[key] = seen
    return [
        {"day": day, "user_id": user_id, "calls": calls, "last_at": last.get((day, user_id))}
        for (day, user_id), calls in totals.items()
    ]
