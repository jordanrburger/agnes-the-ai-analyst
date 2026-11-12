from __future__ import annotations

from typing import Any, cast
from urllib.parse import urlencode

from connectors.sharepoint import crawler
from connectors.sharepoint.access.ancestry import ParentSource
from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.graph_client import SharePointGraphError


class _CrawlerParents:
    def __init__(self, transport: crawler.GraphTransport) -> None:
        self._transport = transport

    async def get_json(self, url: str, *, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await self._transport.get_json(f"{url}?{urlencode(params)}")
        except crawler.GraphGone as exc:
            raise SharePointGraphError("item is gone", status_code=404) from exc
        except crawler.CrawlError as exc:
            raise SharePointGraphError("parent lookup failed") from exc


async def nearest_acl_set(
    connection_id: str, drive_id: str, item_id: str, transport: crawler.GraphTransport
) -> int | None:
    from src.repositories import sharepoint_acl_repo

    repo = sharepoint_acl_repo()
    roots = repo.acl_roots(connection_id, drive_id)
    source = ParentSource(
        cast(AccessHttp, _CrawlerParents(transport)), drive_id, repo.folder_parents(connection_id, drive_id)
    )
    root = await source.nearest_acl_root(item_id, roots)
    if root is None or source.lookup_errors:
        return None
    return roots[root]
