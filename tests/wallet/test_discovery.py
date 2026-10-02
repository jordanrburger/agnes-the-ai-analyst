from __future__ import annotations

import httpx
import pytest

from src.wallet import discovery
from src.wallet.networks import BASE_SEPOLIA
from src.wallet.refusals import Refusal, WalletRefused

USDC = BASE_SEPOLIA.usdc
PAY_TO = "0x52E29e0d2Aa49bfBfC548C0A9F2196F4aa51f3ea"


def _item(resource: str, description: str, amount: str = "3000", **accept_over) -> dict:
    accept = {
        "scheme": "exact",
        "network": BASE_SEPOLIA.caip2,
        "amount": amount,
        "asset": USDC,
        "payTo": PAY_TO,
        "maxTimeoutSeconds": 3600,
        "extra": {"name": "USDC", "version": "2"},
    }
    accept.update(accept_over)
    return {
        "resource": resource,
        "type": "http",
        "accepts": [accept],
        "description": description,
        "extensions": {"bazaar": {"info": {"input": {"method": "POST", "type": "http"}}}},
        "lastUpdated": "2026-10-01T00:00:00Z",
    }


class FakeCatalog:
    def __init__(self, pages: list[list[dict]], fail_from: int | None = None):
        self.pages = pages
        self.fail_from = fail_from
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        offset = int(request.url.params.get("offset", "0"))
        limit = int(request.url.params.get("limit", "100"))
        index = offset // limit
        if self.fail_from is not None and index >= self.fail_from:
            return httpx.Response(500, json={"error": "down"})
        items = self.pages[index] if index < len(self.pages) else []
        total = sum(len(p) for p in self.pages)
        return httpx.Response(
            200,
            json={"items": items, "pagination": {"limit": limit, "offset": offset, "total": total}, "x402Version": 2},
        )


def _default_settings(section, key, default=None):
    return default


@pytest.fixture
def catalog(monkeypatch):
    discovery.clear_cache()
    fake = FakeCatalog([[]])
    monkeypatch.setattr(discovery, "_client", lambda: httpx.Client(transport=httpx.MockTransport(fake.handler)))
    monkeypatch.setattr(discovery, "get_value", _default_settings)
    yield fake
    discovery.clear_cache()


def _serve(monkeypatch, response: httpx.Response) -> None:
    discovery.clear_cache()
    monkeypatch.setattr(discovery, "_client", lambda: httpx.Client(transport=httpx.MockTransport(lambda r: response)))
    monkeypatch.setattr(discovery, "get_value", _default_settings)


def test_filters_to_exact_usdc_on_network_and_sorts_by_price(catalog):
    catalog.pages = [
        [
            _item("https://b.example/weather", "Weather forecast", amount="5000"),
            _item("https://a.example/weather", "Weather now", amount="1000"),
            _item("https://c.example/weather", "Weather mainnet", network="eip155:8453"),
            _item("https://d.example/weather", "Weather other token", asset="0xdead"),
            _item("https://e.example/weather", "Weather batch", scheme="batch-settlement"),
        ]
    ]
    services = discovery.discover("", BASE_SEPOLIA, None, 10)
    assert [s.resource for s in services] == ["https://a.example/weather", "https://b.example/weather"]
    first = services[0]
    assert first.price_usd == "0.001"
    assert first.method == "POST"
    assert first.pay_to == PAY_TO
    assert first.network == BASE_SEPOLIA.caip2
    assert first.scheme == "exact"
    assert first.description == "Weather now"


def test_asset_match_ignores_case(catalog):
    catalog.pages = [[_item("https://a.example/x", "data", asset=USDC.lower())]]
    assert len(discovery.discover("", BASE_SEPOLIA, None, 10)) == 1


def test_query_needs_every_word_case_insensitive(catalog):
    catalog.pages = [
        [
            _item("https://a.example/stocks", "Live STOCK quotes"),
            _item("https://b.example/news", "Stock news headlines"),
            _item("https://quotes.example/x", "Crypto prices"),
        ]
    ]
    found = discovery.discover("stock QUOTES", BASE_SEPOLIA, None, 10)
    assert [s.resource for s in found] == ["https://a.example/stocks"]
    by_resource = discovery.discover("quotes crypto", BASE_SEPOLIA, None, 10)
    assert [s.resource for s in by_resource] == ["https://quotes.example/x"]


def test_max_price_and_limit(catalog):
    catalog.pages = [[_item(f"https://s{i}.example/x", "data", amount=str(1000 * (i + 1))) for i in range(5)]]
    assert [s.price_usd for s in discovery.discover("", BASE_SEPOLIA, 3000, 10)] == ["0.001", "0.002", "0.003"]
    assert len(discovery.discover("", BASE_SEPOLIA, None, 2)) == 2


def test_falls_back_to_max_amount_required(catalog):
    item = _item("https://a.example/x", "legacy")
    del item["accepts"][0]["amount"]
    item["accepts"][0]["maxAmountRequired"] = "2500"
    catalog.pages = [[item]]
    assert discovery.discover("", BASE_SEPOLIA, None, 10)[0].price_usd == "0.0025"


def test_method_defaults_to_get(catalog):
    item = _item("https://a.example/x", "data")
    item.pop("extensions")
    catalog.pages = [[item]]
    assert discovery.discover("", BASE_SEPOLIA, None, 10)[0].method == "GET"


def test_skips_malformed_items(catalog):
    catalog.pages = [
        [
            {"resource": "https://a.example/x"},
            _item("http://plain.example/x", "not https"),
            _item("https://n.example/x", "bad amount", amount="lots"),
            _item("https://z.example/x", "zero", amount="0"),
            "junk",
            _item("https://ok.example/x", "fine"),
        ]
    ]
    assert [s.resource for s in discovery.discover("", BASE_SEPOLIA, None, 10)] == ["https://ok.example/x"]


def test_pages_through_catalog_up_to_cap(catalog):
    catalog.pages = [[_item(f"https://p{p}-{i}.example/x", "data") for i in range(100)] for p in range(7)]
    services = discovery.discover("", BASE_SEPOLIA, None, 1000)
    assert len(services) == discovery.MAX_PAGES * discovery.PAGE_SIZE
    assert len(catalog.requests) == discovery.MAX_PAGES
    assert catalog.requests[0].url.params["type"] == "http"


def test_stops_on_short_page(catalog):
    catalog.pages = [[_item("https://a.example/x", "data")]]
    discovery.discover("", BASE_SEPOLIA, None, 10)
    assert len(catalog.requests) == 1


def test_catalog_is_cached(catalog):
    catalog.pages = [[_item("https://a.example/x", "data")]]
    discovery.discover("", BASE_SEPOLIA, None, 10)
    discovery.discover("data", BASE_SEPOLIA, None, 10)
    assert len(catalog.requests) == 1


def test_cache_expires(catalog, monkeypatch):
    catalog.pages = [[_item("https://a.example/x", "data")]]
    now = [1000.0]
    monkeypatch.setattr(discovery.time, "monotonic", lambda: now[0])
    discovery.discover("", BASE_SEPOLIA, None, 10)
    now[0] += discovery.CACHE_TTL_S + 1
    discovery.discover("", BASE_SEPOLIA, None, 10)
    assert len(catalog.requests) == 2


def test_catalog_failure_is_a_refusal(catalog):
    catalog.fail_from = 0
    with pytest.raises(WalletRefused) as exc:
        discovery.discover("", BASE_SEPOLIA, None, 10)
    assert exc.value.code is Refusal.discovery_unavailable


def test_failure_on_a_later_page_keeps_earlier_pages(catalog):
    catalog.pages = [[_item(f"https://p{i}.example/x", "data") for i in range(100)], []]
    catalog.fail_from = 1
    assert len(discovery.discover("", BASE_SEPOLIA, None, 1000)) == 100


def test_non_json_catalog_is_a_refusal(monkeypatch):
    _serve(monkeypatch, httpx.Response(200, text="<html>"))
    with pytest.raises(WalletRefused) as exc:
        discovery.discover("", BASE_SEPOLIA, None, 10)
    assert exc.value.code is Refusal.discovery_unavailable


def test_oversized_catalog_is_a_refusal(monkeypatch):
    _serve(monkeypatch, httpx.Response(200, content=b"x" * (discovery.MAX_BYTES + 1)))
    with pytest.raises(WalletRefused) as exc:
        discovery.discover("", BASE_SEPOLIA, None, 10)
    assert exc.value.code is Refusal.discovery_unavailable


def test_unreachable_catalog_is_a_refusal(monkeypatch):
    def boom():
        raise httpx.ConnectError("refused")

    discovery.clear_cache()
    monkeypatch.setattr(discovery, "_client", boom)
    monkeypatch.setattr(discovery, "get_value", _default_settings)
    with pytest.raises(WalletRefused) as exc:
        discovery.discover("", BASE_SEPOLIA, None, 10)
    assert exc.value.code is Refusal.discovery_unavailable


def test_discovery_url_setting_is_used(catalog, monkeypatch):
    monkeypatch.setattr(
        discovery,
        "get_value",
        lambda section, key, default=None: "https://catalog.example/list" if key == "discovery_url" else default,
    )
    discovery.discover("", BASE_SEPOLIA, None, 10)
    assert str(catalog.requests[0].url).startswith("https://catalog.example/list?")


def test_default_url_is_the_public_bazaar():
    assert discovery.DEFAULT_DISCOVERY_URL == "https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources"


def test_discovery_url_is_an_editable_setting():
    from app.api.admin import _KNOWN_FIELDS

    field = _KNOWN_FIELDS["wallet"]["discovery_url"]
    assert field["kind"] == "string"
    assert field["default"] == discovery.DEFAULT_DISCOVERY_URL
