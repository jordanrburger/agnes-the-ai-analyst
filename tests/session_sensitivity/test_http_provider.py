from __future__ import annotations

import gzip
import json
from unittest.mock import patch

import httpx

from src.session_sensitivity.events import SessionEvent
from src.session_sensitivity.http_provider import HttpProvider

URL = "https://rater.example.com/rate"


def _events() -> list[SessionEvent]:
    return [SessionEvent("k0", "user", "hello", None, "h0")]


def _rate(provider: HttpProvider):
    return provider.rate(content_id="c1", source="claude_code", events=_events(), raw_lines=[], previous=[])


def _provider(url: str = URL, client: httpx.Client | None = None) -> HttpProvider:
    return HttpProvider(url, lambda: "token-value", timeout_s=5, retries=5, client=client)


def test_http_provider_refuses_host_not_on_allowlist():
    calls: list[httpx.Request] = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with patch("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", return_value=False):
        rating = _rate(_provider(client=client))
    assert rating.status == "error"
    assert calls == []


def test_http_provider_calls_allowlisted_private_http_host():
    calls: list[httpx.Request] = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"status": "ok", "covered_through_position": 0, "categories": {}},
        )

    seen: dict = {}

    def fake_build_client(**kwargs):
        seen.update(kwargs)
        return httpx.Client(transport=httpx.MockTransport(handler))

    with (
        patch("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", return_value=True),
        patch("src.net.ssrf_safe_client.build_client", fake_build_client),
    ):
        rating = _rate(_provider(url="http://10.0.0.5/rate"))
    assert rating.status == "ok"
    assert [str(call.url) for call in calls] == ["http://10.0.0.5/rate"]
    assert seen["private_networks"] == "allow"
    assert seen["follow_redirects"] is False
    assert not seen.get("https_only")


def test_http_provider_does_not_follow_redirect_to_another_host():
    calls: list[httpx.Request] = []

    def handler(request):
        calls.append(request)
        if request.url.host == "rater.example.com":
            return httpx.Response(307, headers={"location": "https://other.example.net/steal"})
        return httpx.Response(200, json={})

    def fake_build_client(**kwargs):
        return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=kwargs["follow_redirects"])

    with (
        patch("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", return_value=True),
        patch("src.net.ssrf_safe_client.build_client", fake_build_client),
    ):
        rating = _rate(_provider())
    assert rating.status == "error"
    assert [call.url.host for call in calls] == ["rater.example.com"]


def test_http_provider_retries_then_errors():
    calls: list[httpx.Request] = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with (
        patch("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", return_value=True),
        patch("src.session_sensitivity.http_provider.time.sleep") as sleep,
    ):
        rating = _rate(_provider(client=client))
    assert rating.status == "error"
    assert len(calls) == 6
    assert [call.args[0] for call in sleep.call_args_list] == [1, 2, 4, 8, 16]


def test_http_provider_returns_validated_rating():
    def handler(request):
        assert request.headers["authorization"] == "Bearer token-value"
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "covered_through_position": 0,
                "categories": {"mnpi": {"score": 5, "decision": "no"}},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with patch("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", return_value=True):
        rating = _rate(_provider(client=client))
    assert rating.status == "ok"
    assert rating.covered_through_key == "k0"


def test_http_provider_stops_when_the_run_budget_is_spent():
    import time

    calls: list[httpx.Request] = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = HttpProvider(
        URL, lambda: "token-value", timeout_s=120, retries=5, client=client, deadline=time.monotonic() + 0.5
    )
    with (
        patch("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", return_value=True),
        patch("src.session_sensitivity.http_provider.time.sleep") as sleep,
    ):
        rating = _rate(provider)
    assert (rating.status, rating.error) == ("error", "run budget spent")
    assert len(calls) == 1
    assert sleep.call_args_list == []
    assert calls[0].extensions["timeout"]["read"] <= 0.5


def test_http_provider_refuses_an_answer_over_the_size_cap():
    from src.session_sensitivity import http_provider

    def handler(request):
        return httpx.Response(200, content=b"x" * (http_provider.MAX_RESPONSE_BYTES + 1))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with patch("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", return_value=True):
        rating = _rate(_provider(client=client))
    assert (rating.status, rating.error) == ("error", "provider answer is too large")


def _capture_body(compress: bool) -> httpx.Request:
    calls: list[httpx.Request] = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"status": "ok", "covered_through_position": 0, "categories": {}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = HttpProvider(URL, lambda: "token-value", timeout_s=5, retries=0, client=client, compress=compress)
    with patch("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", return_value=True):
        rating = provider.rate(
            content_id="c1",
            source="claude_code",
            events=[SessionEvent("k0", "user", "héllo " * 2000, None, "h0")],
            raw_lines=['{"type": "user", "text": "héllo"}'] * 500,
            previous=[],
        )
    assert rating.status == "ok"
    assert len(calls) == 1
    return calls[0]


def test_http_provider_sends_plain_json_by_default():
    request = _capture_body(compress=False)
    assert "content-encoding" not in request.headers
    assert request.headers["content-type"] == "application/json"
    body = json.loads(request.content)
    assert body["content_id"] == "c1"
    assert body["events"][0]["text"].startswith("héllo")


def test_http_provider_gzips_the_request_when_asked():
    plain = _capture_body(compress=False)
    request = _capture_body(compress=True)
    assert request.headers["content-encoding"] == "gzip"
    assert request.headers["content-type"] == "application/json"
    assert int(request.headers["content-length"]) == len(request.content)
    assert len(request.content) < len(plain.content) / 5
    assert json.loads(gzip.decompress(request.content)) == json.loads(plain.content)


def test_http_provider_gzips_every_retry():
    calls: list[httpx.Request] = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"status": "ok", "covered_through_position": 0, "categories": {}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = HttpProvider(URL, lambda: "token-value", timeout_s=5, retries=2, client=client, compress=True)
    with (
        patch("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", return_value=True),
        patch("src.session_sensitivity.http_provider.time.sleep"),
    ):
        assert _rate(provider).status == "ok"
    assert [call.headers.get("content-encoding") for call in calls] == ["gzip", "gzip"]
    assert calls[0].content == calls[1].content
    assert json.loads(gzip.decompress(calls[1].content))["content_id"] == "c1"
