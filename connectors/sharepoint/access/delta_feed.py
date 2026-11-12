from __future__ import annotations

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.graph_client import SharePointGraphError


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


def check_feed_link(link: str | None, feed_path: str | None) -> str | None:
    if link is None or feed_path is None or urlsplit(link).path == feed_path:
        return link
    raise SharePointGraphError(f"delta link outside {feed_path}: {urlsplit(link).path}", status_code=None)


async def iter_delta_pages(
    http: AccessHttp,
    url: str,
    *,
    deadline: float,
    headers: dict[str, str] | None = None,
    feed_path: str | None = None,
) -> AsyncIterator[DeltaPage]:
    next_url: str | None = check_feed_link(url, feed_path)
    while next_url:
        body = await http.get_json(next_url, headers=headers)
        page = DeltaPage(
            list(body.get("value") or []),
            check_feed_link(_link(body, "@odata.nextLink"), feed_path),
            check_feed_link(_link(body, "@odata.deltaLink"), feed_path),
        )
        yield page
        next_url = page.next_link
        if next_url and time.monotonic() > deadline:
            raise DeltaBudgetSpent


async def latest_cursor(
    http: AccessHttp, url: str, params: dict[str, str], *, headers: dict[str, str] | None = None
) -> str | None:
    return _link(await http.get_json(url, headers=headers, params=params), "@odata.deltaLink")
