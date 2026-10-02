from __future__ import annotations

import json

import httpx
import pytest

from src.wallet import catalog
from src.wallet.networks import BASE, BASE_SEPOLIA

USDC = BASE_SEPOLIA.usdc
PAY_TO = "0x52E29e0d2Aa49bfBfC548C0A9F2196F4aa51f3ea"


def _accept(**over) -> dict:
    accept = {
        "scheme": "exact",
        "network": BASE_SEPOLIA.caip2,
        "amount": "3000",
        "asset": USDC,
        "payTo": PAY_TO,
        "maxTimeoutSeconds": 3600,
        "extra": {"name": "USDC", "version": "2"},
    }
    accept.update(over)
    return accept


def _item(resource: str = "https://a.example/x", description: str = "data", accepts=None) -> dict:
    return {
        "resource": resource,
        "type": "http",
        "accepts": accepts if accepts is not None else [_accept()],
        "description": description,
        "extensions": {"bazaar": {"info": {"input": {"method": "post", "type": "http"}}}},
        "lastUpdated": "2026-10-01T08:30:00Z",
    }


def test_row_carries_the_cheapest_exact_usdc_accept():
    rows = catalog.catalog_rows(
        _item(accepts=[_accept(amount="5000"), _accept(amount="1000", payTo="0xcheap"), _accept(amount="10")])
    )
    rows_by_net = {r["network"]: r for r in rows}
    assert set(rows_by_net) == {BASE_SEPOLIA.caip2}
    row = rows_by_net[BASE_SEPOLIA.caip2]
    assert row["amount_atomic"] == 10
    assert row["resource"] == "https://a.example/x"
    assert row["method"] == "POST"
    assert row["asset"] == USDC
    assert row["scheme"] == "exact"
    assert row["max_timeout_s"] == 3600
    assert row["last_updated"].isoformat() == "2026-10-01T08:30:00+00:00"
    raw = json.loads(row["raw"])
    assert raw["accept"]["amount"] == "10"
    assert raw["bazaar"]["info"]["input"]["method"] == "post"


def test_one_row_per_network():
    rows = catalog.catalog_rows(
        _item(accepts=[_accept(), _accept(network=BASE.caip2, asset=BASE.usdc, amount="7"), _accept(network="base")])
    )
    assert sorted(r["network"] for r in rows) == sorted([BASE_SEPOLIA.caip2, BASE.caip2])


def test_v1_network_names_and_asset_case_are_accepted():
    rows = catalog.catalog_rows(_item(accepts=[_accept(network="base-sepolia", asset=USDC.lower())]))
    assert [r["network"] for r in rows] == [BASE_SEPOLIA.caip2]


@pytest.mark.parametrize(
    "accept",
    [
        _accept(scheme="batch-settlement"),
        _accept(asset="0xdead"),
        _accept(network="eip155:1"),
        _accept(amount="lots"),
        _accept(amount="0"),
        _accept(payTo=""),
    ],
)
def test_unpayable_accepts_are_skipped(accept):
    assert catalog.catalog_rows(_item(accepts=[accept])) == []


def test_max_amount_required_is_a_fallback():
    accept = _accept()
    del accept["amount"]
    accept["maxAmountRequired"] = "2500"
    assert catalog.catalog_rows(_item(accepts=[accept]))[0]["amount_atomic"] == 2500


def test_method_defaults_to_get_and_bad_items_are_skipped():
    item = _item()
    item.pop("extensions")
    assert catalog.catalog_rows(item)[0]["method"] == "GET"
    assert catalog.catalog_rows(_item(resource="http://plain.example/x")) == []
    assert catalog.catalog_rows({"resource": "https://a.example/x"}) == []
    assert catalog.catalog_rows("junk") == []
    assert catalog.catalog_rows(_item(resource="https://a.example/" + "x" * catalog.MAX_RESOURCE_CHARS)) == []


def test_raw_and_description_are_capped():
    item = _item(description="d" * (catalog.MAX_DESCRIPTION_CHARS + 50))
    item["extensions"]["bazaar"]["blob"] = "x" * (catalog.MAX_RAW_BYTES + 1)
    row = catalog.catalog_rows(item)[0]
    assert len(row["description"]) == catalog.MAX_DESCRIPTION_CHARS
    assert len(row["raw"]) <= catalog.MAX_RAW_BYTES
    assert "bazaar" not in json.loads(row["raw"])


def _encodes(value) -> bool:
    try:
        json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def test_nul_bytes_are_stripped_from_every_stored_string():
    item = _item(resource="https://a.example/x\x00y", description="da\x00ta", accepts=[_accept(payTo=PAY_TO + "\x00")])
    item["extensions"]["bazaar"]["note"] = "n\x00ote"
    item["extensions"]["bazaar"]["k\x00ey"] = "v"
    row = catalog.catalog_rows(item)[0]
    assert row["resource"] == "https://a.example/xy"
    assert row["description"] == "data"
    assert row["pay_to"] == PAY_TO
    assert "\x00" not in row["raw"]
    assert "\\u0000" not in row["raw"]
    raw = json.loads(row["raw"])
    assert raw["bazaar"]["note"] == "note"
    assert raw["bazaar"]["key"] == "v"


def test_values_that_are_not_utf8_are_dropped():
    item = _item(description="bad \ud800 text")
    item["extensions"]["bazaar"]["note"] = "\udfff"
    item["extensions"]["bazaar"]["\ud800"] = "v"
    item["accepts"][0]["extra"] = {"name": "\ud800"}
    row = catalog.catalog_rows(item)[0]
    assert row["description"] == ""
    assert _encodes(row)
    raw = json.loads(row["raw"])
    assert "note" not in raw["bazaar"]
    assert "name" not in raw["accept"]["extra"]
    assert len(raw["bazaar"]) == 1


def test_a_resource_or_pay_to_that_is_not_utf8_skips_the_listing():
    assert catalog.catalog_rows(_item(resource="https://a.example/\ud800")) == []
    assert catalog.catalog_rows(_item(accepts=[_accept(payTo="0x\ud800")])) == []


def _page(response: httpx.Response):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: response))
    return catalog.fetch_page(client, "https://catalog.example/list", 0)


def test_fetch_page_reads_items_and_total():
    items, total = _page(
        httpx.Response(200, json={"items": [_item(), "junk"], "pagination": {"limit": 1000, "offset": 0, "total": 9}})
    )
    assert len(items) == 1
    assert total == 9


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json={}),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"nope": []}),
        httpx.Response(200, content=b"x" * 64),
    ],
)
def test_fetch_page_failures_are_catalog_errors(response, monkeypatch):
    monkeypatch.setattr(catalog, "MAX_PAGE_BYTES", 32)
    with pytest.raises(catalog.CatalogError):
        _page(response)


def test_fetch_page_transport_error_is_a_catalog_error():
    def boom(request):
        raise httpx.ConnectError("refused")

    client = httpx.Client(transport=httpx.MockTransport(boom))
    with pytest.raises(catalog.CatalogError):
        catalog.fetch_page(client, "https://catalog.example/list", 0)


def test_limits():
    assert catalog.PAGE_SIZE == 1000
    assert catalog.MAX_PAGES * catalog.PAGE_SIZE >= 100_000
    assert catalog.RUN_DEADLINE_S == 15 * 60
    assert catalog.PAGE_TIMEOUT_S == 20.0
    assert catalog.MAX_PAGE_BYTES == 20 * 1024 * 1024


def test_discovery_url_setting_is_used(monkeypatch):
    monkeypatch.setattr(
        catalog,
        "get_value",
        lambda section, key, default=None: "https://catalog.example/list" if key == "discovery_url" else default,
    )
    assert catalog.catalog_url() == "https://catalog.example/list"
    monkeypatch.setattr(catalog, "get_value", lambda section, key, default=None: "  ")
    assert catalog.catalog_url() == catalog.DEFAULT_DISCOVERY_URL


def test_default_url_is_the_public_bazaar():
    assert catalog.DEFAULT_DISCOVERY_URL == "https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources"


def test_discovery_url_is_an_editable_setting():
    from app.api.admin import _KNOWN_FIELDS

    field = _KNOWN_FIELDS["wallet"]["discovery_url"]
    assert field["kind"] == "string"
    assert field["default"] == catalog.DEFAULT_DISCOVERY_URL


def test_client_is_https_only_without_redirects(monkeypatch):
    seen = {}

    def fake_build_client(**kwargs):
        seen.update(kwargs)
        return "client"

    monkeypatch.setattr(catalog, "build_client", fake_build_client)
    assert catalog._client() == "client"
    assert seen == {"timeout": catalog.PAGE_TIMEOUT_S, "follow_redirects": False, "https_only": True}
