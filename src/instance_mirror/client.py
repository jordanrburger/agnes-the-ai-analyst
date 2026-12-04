from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import httpx

from src.instance_mirror.entities import WIRE_VERSION

BASE_PATH = "/api/instance-mirror"
TIMEOUT_S = 120.0


class SourceError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class SourceClient:
    def __init__(self, source_url: str, token: str, *, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(
            base_url=source_url.rstrip("/") + BASE_PATH,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=TIMEOUT_S,
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> SourceClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            response = self._client.get(path, params={k: v for k, v in (params or {}).items() if v is not None})
        except httpx.HTTPError as exc:
            raise SourceError(f"source unreachable: {type(exc).__name__}") from None
        if response.status_code != 200:
            code = ""
            try:
                detail = response.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            if isinstance(detail, dict):
                code = str(detail.get("code") or detail.get("error") or "")
            elif isinstance(detail, str):
                code = detail[:200]
            raise SourceError(f"source answered {response.status_code} {code}".strip(), response.status_code)
        body = response.json()
        if not isinstance(body, dict):
            raise SourceError("source answered with an unexpected body")
        if "wire" in body and body["wire"] != WIRE_VERSION:
            raise SourceError(f"source speaks wire version {body['wire']}, this instance speaks {WIRE_VERSION}")
        return body

    def manifest(self) -> dict[str, Any]:
        return self._get("/manifest")

    def rows(
        self, entity: str, after_at: str | None, after_key: str | None, limit: int, since: str | None = None
    ) -> dict[str, Any]:
        return self._get(
            "/rows",
            {"entity": entity, "after_at": after_at, "after_key": after_key, "limit": limit, "since": since},
        )

    def children(
        self,
        entity: str,
        child: str,
        root_ids: Sequence[str],
        after: Sequence[str] | None,
        limit: int,
        since: str | None = None,
    ) -> dict[str, Any]:
        return self._get(
            "/children",
            {
                "entity": entity,
                "child": child,
                "roots": json.dumps(list(root_ids), ensure_ascii=False),
                "after": json.dumps(list(after)) if after else None,
                "limit": limit,
                "since": since,
            },
        )

    def rows_by_ids(self, entity: str, ids: Sequence[str], since: str | None = None) -> dict[str, Any]:
        return self._get("/rows", {"entity": entity, "ids": json.dumps(list(ids), ensure_ascii=False), "since": since})

    def eligible(self, entity: str, after: str | None, limit: int, since: str | None = None) -> dict[str, Any]:
        return self._get("/eligible", {"entity": entity, "after": after, "limit": limit, "since": since})

    def eligible_children(self, entity: str, child: str, root_ids: Sequence[str]) -> dict[str, Any]:
        return self._get(
            "/eligible", {"entity": entity, "child": child, "roots": json.dumps(list(root_ids), ensure_ascii=False)}
        )
