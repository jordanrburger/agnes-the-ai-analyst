from __future__ import annotations

import json
import re
from typing import Any

from app.web.spa import match_spa_route

_BOOTSTRAP = re.compile(r'<script id="agnes-bootstrap" type="application/json">(.*?)</script>', re.DOTALL)


def page_refusal(client: Any, path: str, **request: Any) -> dict[str, Any] | None:
    response = client.get("/api/page-data/refusal", params={"path": path}, **request)
    assert response.status_code == 200, response.text
    return response.json()["error"]


def refused_with(client: Any, path: str, **request: Any) -> int | None:
    error = page_refusal(client, path, **request)
    return error["code"] if error else None


def page_bootstrap(client: Any, path: str, **request: Any) -> dict[str, Any]:
    response = client.get(path, follow_redirects=False, **request)
    assert response.status_code == 200, response.status_code
    match = _BOOTSTRAP.search(response.text)
    assert match, "the page is not the SPA shell"
    return json.loads(match.group(1))


def closed_guard(client: Any, path: str, **request: Any) -> str | None:
    matched = match_spa_route(path.split("?", 1)[0])
    assert matched is not None and matched[0].guard, f"{path} is not a guarded page"
    guard = matched[0].guard
    return guard if page_bootstrap(client, path, **request)["flags"]["guards"][guard] is False else None
