import json

import httpx
import pytest

from src.wallet import merchants
from src.wallet.merchants import ManifestFacts, check_payee, fetch_manifest, manifest_facts
from src.wallet.networks import BASE_SEPOLIA
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.x402 import PaymentRequirement

PAYEE = "0xB28bcb21a054ffeeb6ce62d0f1bb0175c022d2c6"


def _req(pay_to=PAYEE):
    return PaymentRequirement(
        version=2,
        scheme="exact",
        network=BASE_SEPOLIA.caip2,
        asset=BASE_SEPOLIA.usdc,
        pay_to=pay_to,
        amount=20000,
        max_timeout_s=60,
        resource="https://m.example/api",
    )


def _install(monkeypatch, handler):
    def build(**kwargs):
        assert kwargs["https_only"] is True
        assert kwargs["follow_redirects"] is False
        return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)

    monkeypatch.setattr(merchants, "build_client", build)


def test_manifest_payee_mismatch_refused():
    facts = manifest_facts({"payment": {"payTo": "0x" + "1" * 40}}, BASE_SEPOLIA)
    with pytest.raises(WalletRefused) as exc:
        check_payee(_req(), facts)
    assert exc.value.code is Refusal.payee_mismatch


def test_payee_match_is_case_insensitive_and_absent_payee_passes():
    check_payee(_req(), ManifestFacts(PAYEE.lower(), None, None, None))
    check_payee(_req(), ManifestFacts(None, None, None, None))


def test_missing_manifest_is_not_a_refusal(monkeypatch):
    _install(monkeypatch, lambda request: httpx.Response(404))
    assert fetch_manifest("https://m.example") is None


def test_manifest_falls_back_to_agent_json(monkeypatch):
    def handler(request):
        if request.url.path == "/agent.json":
            return httpx.Response(200, content=json.dumps({"service": "S"}))
        return httpx.Response(404)

    _install(monkeypatch, handler)
    assert fetch_manifest("https://m.example/") == {"service": "S"}


def test_manifest_size_cap(monkeypatch):
    big = json.dumps({"service": "x" * (300 * 1024)})
    _install(monkeypatch, lambda request: httpx.Response(200, content=big))
    assert fetch_manifest("https://m.example") is None


def test_manifest_non_object_or_non_json_is_none(monkeypatch):
    _install(monkeypatch, lambda request: httpx.Response(200, content="[1]"))
    assert fetch_manifest("https://m.example") is None
    _install(monkeypatch, lambda request: httpx.Response(200, content="nope"))
    assert fetch_manifest("https://m.example") is None


def test_manifest_network_error_is_none(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("boom")

    _install(monkeypatch, handler)
    assert fetch_manifest("https://m.example") is None


def test_facts_extract_payee_operator_name_and_max_tool_price():
    facts = manifest_facts(
        {
            "service": "TickTape",
            "operator": "Op s.r.o.",
            "payment": {"payTo": PAYEE},
            "tools": {"a": {"price_usd": 0.02}, "b": {"price_usd": 5.0}, "c": {"note": "x"}},
        },
        BASE_SEPOLIA,
    )
    assert facts == ManifestFacts(PAYEE, "Op s.r.o.", "TickTape", 5_000_000)


def test_facts_explicit_max_per_call_wins_and_junk_is_none():
    facts = manifest_facts(
        {"payment": {"max_per_call_usd": "0.5"}, "tools": {"a": {"price_usd": 9}}},
        BASE_SEPOLIA,
    )
    assert facts.max_per_call_atomic == 500_000
    junk = manifest_facts({"payment": {"payTo": 5, "max_per_call_usd": "abc"}, "tools": []}, BASE_SEPOLIA)
    assert junk == ManifestFacts(None, None, None, None)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://merchant.test", "https://merchant.test"),
        ("https://merchant.test/data?x=1", "https://merchant.test"),
        ("https://merchant.test:443/data", "https://merchant.test"),
        ("HTTPS://MERCHANT.Test/data", "https://merchant.test"),
        ("https://merchant.test./data", "https://merchant.test"),
        ("https://Merchant.Test.:443", "https://merchant.test"),
        ("https://bücher.test/data", "https://xn--bcher-kva.test"),
        ("https://BÜCHER.test:443", "https://xn--bcher-kva.test"),
        ("https://merchant.test:8443/data", "https://merchant.test:8443"),
        ("https://[::1]:8443/data", "https://[::1]:8443"),
    ],
)
def test_canonical_origin_matches_what_the_client_connects_to(url, expected):
    from src.wallet.merchants import canonical_origin

    assert canonical_origin(url) == expected


@pytest.mark.parametrize(
    "url",
    ["http://merchant.test", "https://user:pw@merchant.test", "https:///path", "ftp://merchant.test", "not a url"],
)
def test_canonical_origin_refuses_non_https_and_credentials(url):
    from src.wallet.merchants import canonical_origin

    with pytest.raises(ValueError):
        canonical_origin(url)
