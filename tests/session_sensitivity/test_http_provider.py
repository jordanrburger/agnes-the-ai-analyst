from __future__ import annotations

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
