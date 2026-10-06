import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.wallet.access_adapters import (
    ADAPTERS,
    APIFY,
    CREDENTIAL_FAILURE_REASONS,
    EXTRACTION_FAILURE_REASONS,
    AccessExtractionFailed,
    adapter_for,
    adapter_tool,
    is_adapter_purchase_url,
)
from src.wallet.networks import network_for
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.x402 import parse_payment_required, select_requirement

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "wallet_apify"
TOKEN = "apify_api_" + "A1b2C3d4" * 4
PURCHASED_AT = datetime(2026, 10, 4, 10, 0, tzinfo=UTC)


def _fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _purchase_body(**overrides) -> bytes:
    doc = json.loads(_fixture("purchase_response.json"))
    doc["token"] = TOKEN
    doc.update(overrides)
    return json.dumps({k: v for k, v in doc.items() if v is not None}).encode()


def test_apify_purchase_url_whole_dollars_only():
    assert APIFY.purchase_url(1_000_000) == (
        "https://agi.apify.com/protocols/x402/prepaid-tokens?amount=1&currency=usd"
    )
    assert APIFY.purchase_url(25_000_000).endswith("?amount=25&currency=usd")
    for bad in (1_500_000, 999_999, 0, -1_000_000):
        with pytest.raises(WalletRefused) as exc:
            APIFY.purchase_url(bad)
        assert exc.value.code is Refusal.invalid_access_amount


def test_extract_reads_token_expiry_balance():
    now = PURCHASED_AT + timedelta(minutes=1)
    cred = APIFY.extract(201, _purchase_body(), PURCHASED_AT, now)
    assert cred.token == TOKEN
    assert cred.expires_at == datetime(2026, 10, 18, 10, 0, tzinfo=UTC)
    assert cred.balance_atomic == 1_000_000
    assert TOKEN not in repr(cred)
    assert APIFY.extract(200, _purchase_body(), PURCHASED_AT, now) == cred


def test_live_tools_list_carries_injected_tools_the_allowlist_drops():
    names = list(_captured_tools())
    assert len(names) == 7
    allowed = [n for n in names if APIFY.allows_upstream(n)]
    assert sorted(allowed) == sorted(APIFY.upstream_names)
    assert "get-actor-run" in allowed
    assert sorted(set(names) - set(allowed)) == ["abort-actor-run", "get-key-value-store-record"]


def test_extract_balance_missing_is_unknown_not_zero():
    cred = APIFY.extract(200, _purchase_body(remainingBalanceUsd=None), PURCHASED_AT, PURCHASED_AT)
    assert cred.balance_atomic is None
    zero = APIFY.extract(200, _purchase_body(remainingBalanceUsd=0), PURCHASED_AT, PURCHASED_AT)
    assert zero.balance_atomic == 0
    fractional = APIFY.extract(200, _purchase_body(remainingBalanceUsd=4.37), PURCHASED_AT, PURCHASED_AT)
    assert fractional.balance_atomic == 4_370_000
    for odd in ("5", True, -1, [1]):
        cred = APIFY.extract(200, _purchase_body(remainingBalanceUsd=odd), PURCHASED_AT, PURCHASED_AT)
        assert cred.balance_atomic is None


def test_expiry_anchored_to_purchase_time():
    far = (PURCHASED_AT + timedelta(days=60)).isoformat()
    later = PURCHASED_AT + timedelta(days=3)
    cred = APIFY.extract(200, _purchase_body(expiresAt=far), PURCHASED_AT, later)
    assert cred.expires_at == PURCHASED_AT + timedelta(days=14)
    missing = APIFY.extract(200, _purchase_body(expiresAt=None), PURCHASED_AT, later)
    assert missing.expires_at == PURCHASED_AT + timedelta(days=14)
    unparseable = APIFY.extract(200, _purchase_body(expiresAt="soon"), PURCHASED_AT, later)
    assert unparseable.expires_at == PURCHASED_AT + timedelta(days=14)


@pytest.mark.parametrize("malformed", ["garbage", "2026-10-10T10:00:00", 1760000000, [], {"at": "x"}])
def test_malformed_expiry_keeps_the_paid_credential_until_purchase_plus_14_days(malformed):
    later = PURCHASED_AT + timedelta(days=1)
    cred = APIFY.extract(201, _purchase_body(expiresAt=malformed), PURCHASED_AT, later)
    assert cred.token == TOKEN
    assert cred.expires_at == PURCHASED_AT + timedelta(days=14)


@pytest.mark.parametrize(
    ("raw", "atomic"),
    [("0.9999999", 999_999), ("0.00001234", 12), ("0.0000009", 0), ("1e60", None), ("1000000000.000001", None)],
)
def test_balance_rounds_down_to_atomic_and_caps(raw, atomic):
    body = ('{"remainingBalanceUsd": ' + raw + "}").encode()
    assert APIFY.parse_balance(body) == atomic
    purchase = ('{"token": "' + TOKEN + '", "remainingBalanceUsd": ' + raw + "}").encode()
    assert APIFY.extract(201, purchase, PURCHASED_AT, PURCHASED_AT).balance_atomic == atomic


def test_balance_cap_fits_a_bigint_column():
    from src.wallet.access_adapters import MAX_BALANCE_ATOMIC

    assert MAX_BALANCE_ATOMIC < 2**63 - 1
    assert APIFY.parse_balance(b'{"remainingBalanceUsd": 1000000000}') == MAX_BALANCE_ATOMIC


def test_extract_rejects_already_expired():
    past = (PURCHASED_AT - timedelta(minutes=1)).isoformat()
    with pytest.raises(AccessExtractionFailed) as exc:
        APIFY.extract(200, _purchase_body(expiresAt=past), PURCHASED_AT, PURCHASED_AT)
    assert exc.value.reason == "expired"
    with pytest.raises(AccessExtractionFailed) as exc:
        APIFY.extract(200, _purchase_body(), PURCHASED_AT, PURCHASED_AT + timedelta(days=15))
    assert exc.value.reason == "expired"


def test_extract_failure_reason_has_no_body_bytes():
    cases = [
        (200, b"<html>apify_api_secret</html>", "not_json"),
        (200, b"\xff\xfe", "not_json"),
        (200, b'["apify_api_secret"]', "not_json"),
        (200, json.dumps({"tok": "apify_api_secret"}).encode(), "token_missing"),
        (200, json.dumps({"token": ""}).encode(), "token_missing"),
        (500, _purchase_body(), "token_missing"),
        (200, json.dumps({"token": "apify api secret"}).encode(), "token_invalid"),
        (200, json.dumps({"token": "apify_api_ésecret"}).encode(), "token_invalid"),
        (200, json.dumps({"token": "a" * 4097}).encode(), "token_invalid"),
        (200, json.dumps({"token": 12345}).encode(), "token_invalid"),
    ]
    for status, body, reason in cases:
        with pytest.raises(AccessExtractionFailed) as exc:
            APIFY.extract(status, body, PURCHASED_AT, PURCHASED_AT)
        assert exc.value.reason == reason
        assert exc.value.reason in EXTRACTION_FAILURE_REASONS
        assert "secret" not in str(exc.value)
        assert TOKEN not in str(exc.value)
        assert "secret" not in repr(exc.value)


def test_extract_rejects_oversized_body():
    body = _purchase_body(padding="x" * APIFY.max_response_bytes)
    with pytest.raises(AccessExtractionFailed) as exc:
        APIFY.extract(200, body, PURCHASED_AT, PURCHASED_AT)
    assert exc.value.reason == "too_large"
    assert APIFY.max_response_bytes == 65536


def test_parse_balance_fixture_and_unknown_shape():
    assert APIFY.parse_balance(_fixture("balance_response.json")) == 1_000_000
    assert APIFY.parse_balance(json.dumps({"remainingBalanceUsd": 0}).encode()) == 0
    assert APIFY.parse_balance(json.dumps({"remainingBalanceUsd": 0.25}).encode()) == 250_000
    assert APIFY.parse_balance(_fixture("balance_invalid_token.json")) is None
    for body in (
        b"",
        b"nope",
        b"[]",
        b'{"balance": 3}',
        b'{"remainingBalanceUsd": "3"}',
        b'{"remainingBalanceUsd": -2}',
    ):
        assert APIFY.parse_balance(body) is None


def _captured_tools() -> dict[str, dict]:
    doc = json.loads(_fixture("tools_list.json"))
    return {t["name"]: t["inputSchema"] for t in doc["tools"]}


def test_pinned_schemas_match_captured_tools_list():
    captured = _captured_tools()
    for tool in APIFY.tools:
        upstream = captured[tool.upstream_name]
        assert set(tool.input_schema["properties"]) <= set(upstream["properties"])
        assert set(tool.input_schema.get("required", [])) >= set(upstream.get("required", []))
        for name, prop in tool.input_schema["properties"].items():
            real = upstream["properties"][name]
            if "maximum" in real and "maximum" in prop:
                assert prop["maximum"] <= real["maximum"]
            if "minimum" in real and "minimum" in prop:
                assert prop["minimum"] >= real["minimum"]
            if "type" in real and real["type"] != "number":
                assert prop["type"] == real["type"]


def test_search_actors_pins_the_verified_input():
    _, tool = adapter_tool("apify_search_actors")
    props = tool.input_schema["properties"]
    assert set(props) == {"keywords", "limit", "offset"}
    assert props["limit"]["minimum"] == 1 and props["limit"]["maximum"] == 10
    assert props["offset"]["minimum"] == 0


def test_call_actor_exposes_the_spend_cap():
    _, tool = adapter_tool("apify_call_actor")
    props = tool.input_schema["properties"]
    assert set(props) == {"actor", "input", "waitSecs", "callOptions"}
    assert tool.input_schema["required"] == ["actor", "input"]
    assert "maxTotalChargeUsd" in props["callOptions"]["properties"]
    assert props["callOptions"]["additionalProperties"] is False
    assert tool.mutating is True


def test_tool_set_is_bounded_and_pinned():
    exposed = {t.exposed_name: t.upstream_name for t in APIFY.tools}
    assert exposed == {
        "apify_search_actors": "search-actors",
        "apify_fetch_actor_details": "fetch-actor-details",
        "apify_call_actor": "call-actor",
        "apify_get_actor_run": "get-actor-run",
        "apify_get_dataset_items": "get-dataset-items",
    }
    assert APIFY.mcp_endpoint == (
        "https://mcp.apify.com/?tools=search-actors,fetch-actor-details,call-actor,get-actor-run,get-dataset-items"
    )
    assert APIFY.upstream_names == frozenset(exposed.values())
    assert APIFY.required_upstream_names == frozenset(exposed.values()) - {"get-actor-run"}
    for blocked in ("abort-actor-run", "get-key-value-store-record"):
        assert not APIFY.allows_upstream(blocked)
    for name in exposed.values():
        assert APIFY.allows_upstream(name)
    assert [t.exposed_name for t in APIFY.tools if t.mutating] == ["apify_call_actor"]
    for tool in APIFY.tools:
        assert tool.input_schema["type"] == "object"
        assert tool.input_schema["additionalProperties"] is False
        assert "access_id" not in tool.input_schema["properties"]
        assert "Purchased Access" in tool.description
        assert "access_id" in tool.description
        assert "untrusted" in tool.description
    assert adapter_tool("apify_abort_actor_run") is None
    assert adapter_tool("apify_get_key_value_store_record") is None
    run = adapter_tool("apify_get_actor_run")
    assert run is not None and run[1].mutating is False
    assert run[1].input_schema["required"] == ["runId"]
    assert run[1].input_schema["properties"]["waitSecs"]["maximum"] == 45
    found = adapter_tool("apify_get_dataset_items")
    assert found is not None and found[0] is APIFY
    get_items = found[1].input_schema
    assert get_items["required"] == ["datasetId"]
    assert get_items["properties"]["limit"]["maximum"] == 1000


def test_adapter_registry_and_constants():
    assert dict(ADAPTERS) == {"apify": APIFY}
    assert adapter_for("apify") is APIFY
    with pytest.raises(WalletRefused) as exc:
        adapter_for("stripe")
    assert exc.value.code is Refusal.access_adapter_unknown
    assert APIFY.network_key == "base"
    assert APIFY.balance_url == "https://agi.apify.com/prepaid-tokens/balance"
    assert APIFY.min_amount_atomic == 1_000_000
    assert APIFY.max_lifetime == timedelta(days=14)
    assert APIFY.settled_replay is False
    assert APIFY.display_name == "Apify"
    assert CREDENTIAL_FAILURE_REASONS == frozenset(
        {
            "abandoned",
            "purchase_refused",
            "purchase_released",
            "delivery_unrecoverable",
            "extraction_failed",
            "validation_failed",
            "operation_lost",
        }
    )
    assert EXTRACTION_FAILURE_REASONS == frozenset(
        {"not_json", "token_missing", "token_invalid", "expired", "too_large"}
    )


def test_only_the_base_usdc_accept_is_usable():
    lines = _fixture("terms_402_headers.txt").decode().splitlines()[1:]
    headers = dict(line.split(": ", 1) for line in lines if ": " in line)
    terms = _fixture("terms_402.json")
    assert json.loads(base64.b64decode(headers["payment-required"])) == json.loads(terms)
    reqs = parse_payment_required(headers, terms)
    assert len(reqs) == 3
    chosen = select_requirement(reqs, network_for(APIFY.network_key))
    assert chosen.network == "eip155:8453"
    assert chosen.asset == "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
    assert chosen.amount == 1_000_000


@pytest.mark.parametrize(
    "url",
    [
        "https://agi.apify.com/protocols/x402/prepaid-tokens",
        "https://agi.apify.com/protocols/x402/prepaid-tokens?amount=1&currency=usd",
        "https://AGI.Apify.COM/protocols/x402/prepaid-tokens/",
        "https://agi.apify.com./protocols/x402/prepaid-tokens",
        "https://agi.apify.com:443/protocols/x402/prepaid-tokens",
        "https://agi.apify.com/protocols/x402/prepaid-tokens/extra",
        "https://agi.apify.com//protocols//x402/prepaid-tokens",
        "https://agi.apify.com/protocols/x402/other/../prepaid-tokens",
        "https://agi.apify.com/protocols/x402/%70repaid-tokens",
        "https://agi.apify.com/protocols/x402/%2570repaid-tokens",
        "https://agi.apify.com/Protocols/X402/Prepaid-Tokens",
        "https://user@agi.apify.com/protocols/x402/prepaid-tokens#frag",
        "https://agi.apify.com/protocols/x402/prepaid-tokens;v=1",
        "https://agi.apify.com/protocols\\x402\\prepaid-tokens",
    ],
)
def test_is_adapter_purchase_url_matches_path_prefix_ignores_query_and_case(url):
    assert is_adapter_purchase_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://agi.apify.com/protocols/x402/prepaid-tokens-other",
        "https://agi.apify.com/prepaid-tokens/balance",
        "https://agi.apify.com/protocols/x402",
        "https://mcp.apify.com/protocols/x402/prepaid-tokens",
        "https://agi.apify.com.evil.example/protocols/x402/prepaid-tokens",
        "https://agi.apify.com:8443/protocols/x402/prepaid-tokens",
        "ftp://agi.apify.com/protocols/x402/prepaid-tokens",
        "not a url",
        "",
    ],
)
def test_is_adapter_purchase_url_leaves_other_urls(url):
    assert is_adapter_purchase_url(url) is False


def test_plain_http_purchase_path_still_counts():
    assert is_adapter_purchase_url("http://agi.apify.com/protocols/x402/prepaid-tokens") is True


def test_every_adapter_pins_each_tool_it_allows():
    from urllib.parse import parse_qs, urlsplit

    from src.wallet.access_adapters import ADAPTERS

    for adapter in ADAPTERS.values():
        pinned = parse_qs(urlsplit(adapter.mcp_endpoint).query)["tools"][0].split(",")
        assert set(pinned) == adapter.upstream_names, adapter.key
