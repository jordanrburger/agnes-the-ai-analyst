from __future__ import annotations

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from connectors.sharepoint.access.http import AccessHttp


class DeltaBudgetSpent(Exception):
    pass


@dataclass(frozen=True)
class DeltaPage:
    rows: list[dict[str, Any]]
    next_link: str | None
    delta_link: str | None

    @property
    def cursor(self) -> str | None:
        return self.next_link or self.delta_link


def _link(body: dict[str, Any], key: str) -> str | None:
    value = body.get(key)
    return str(value) if value else None


async def iter_delta_pages(
    http: AccessHttp, url: str, *, deadline: float, headers: dict[str, str] | None = None
) -> AsyncIterator[DeltaPage]:
    next_url: str | None = url
    while next_url:
        body = await http.get_json(next_url, headers=headers)
        page = DeltaPage(list(body.get("value") or []), _link(body, "@odata.nextLink"), _link(body, "@odata.deltaLink"))
        yield page
        next_url = page.next_link
        if next_url and time.monotonic() > deadline:
            raise DeltaBudgetSpent


async def latest_cursor(
    http: AccessHttp, url: str, params: dict[str, str], *, headers: dict[str, str] | None = None
) -> str | None:
    return _link(await http.get_json(url, headers=headers, params=params), "@odata.deltaLink")
