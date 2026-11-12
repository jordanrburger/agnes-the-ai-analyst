from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from connectors.sharepoint import graph_client
from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.graph_batch import batch_get
from connectors.sharepoint.settings import SharePointSettings

SETTINGS = SharePointSettings(tenant_id="t", client_id="c", private_key="pem", credential_source="vault")


class _Throttles:
    def __init__(self) -> None:
        self.waits: list[float] = []

    async def acquire(self, units: int) -> None:
        return None

    def on_throttle(self, retry_after_s: float) -> None:
        self.waits.append(retry_after_s)


@pytest.fixture(autouse=True)
def _fake_token(monkeypatch):
    async def token(*_a, **_k):
        return "tok"

    monkeypatch.setattr(graph_client, "get_app_token", token)


def _run(handler, paths, limiter=None):
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    async def go():
        async with AccessHttp(SETTINGS, limiter=limiter, transport=httpx.MockTransport(handler), sleep=sleep) as http:
            return await batch_get(http, paths, units_per_request=5)

    return asyncio.run(go()), slept


def test_throttled_sub_requests_are_retried_after_retry_after():
    seen: dict[str, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        responses = []
        for sub in json.loads(request.content)["requests"]:
            seen[sub["url"]] = seen.get(sub["url"], 0) + 1
            if sub["url"].endswith("odd") and seen[sub["url"]] == 1:
                responses.append({"id": sub["id"], "status": 429, "headers": {"Retry-After": "7"}})
            else:
                responses.append({"id": sub["id"], "status": 200, "body": {"value": [sub["url"]]}})
        return httpx.Response(200, json={"responses": responses})

    paths = [f"/items/{i}/{'odd' if i % 2 else 'even'}" for i in range(30)]
    limiter = _Throttles()
    results, slept = _run(handler, paths, limiter)
    assert {p: r.status for p, r in results.items()} == {p: 200 for p in paths}
    assert results["/items/1/odd"].body["value"] == ["/items/1/odd"]
    assert 7.0 in slept and limiter.waits


def test_next_link_in_a_sub_response_is_followed():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"value": ["second"]})
        sub = json.loads(request.content)["requests"][0]
        body = {"value": ["first"], "@odata.nextLink": f"{graph_client.GRAPH_BASE}/items/1/permissions?$skiptoken=x"}
        return httpx.Response(200, json={"responses": [{"id": sub["id"], "status": 200, "body": body}]})

    results, _ = _run(handler, ["/items/1/permissions"])
    assert results["/items/1/permissions"].body["value"] == ["first", "second"]


def test_a_sub_request_that_keeps_failing_returns_its_status():
    def handler(request: httpx.Request) -> httpx.Response:
        subs = json.loads(request.content)["requests"]
        return httpx.Response(
            200,
            json={
                "responses": [
                    {"id": s["id"], "status": 503 if s["url"] == "/bad" else 404, "headers": {"Retry-After": "1"}}
                    for s in subs
                ]
            },
        )

    results, _ = _run(handler, ["/bad", "/gone"])
    assert results["/bad"].status == 503
    assert results["/gone"].status == 404
