from __future__ import annotations

import asyncio
import base64
import json

import httpx
import pytest

from app.chat import runner

WALLET_AGENT_TOOLS = ("wallet_paid_fetch", "wallet_status", "wallet_discover")


def _tool_map():
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http

    return {t.name: t for t in asyncio.run(mcp_http.mcp.list_tools())}


def _call(name: str, monkeypatch, handler, **kwargs):
    import app.api.mcp_http as mcp_mod

    real = httpx.AsyncClient

    class Client(real):
        def __init__(self, *args, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kw)

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    reset = mcp_mod._current_token.set("caller-token")
    try:
        return asyncio.run(getattr(mcp_mod, name)(**kwargs))
    finally:
        mcp_mod._current_token.reset(reset)


def test_agent_wallet_tools_are_foundation_tools_behind_the_wallet_switch(monkeypatch):
    from app.api.mcp import foundation_tools

    for name in WALLET_AGENT_TOOLS:
        assert name in foundation_tools.FOUNDATION_TOOL_NAMES
    monkeypatch.setattr("app.instance_config.feature_enabled_with_legacy", lambda *a, **k: False)
    assert set(WALLET_AGENT_TOOLS) <= foundation_tools.feature_hidden_tool_names()


def test_only_the_purchase_tool_is_not_read_only():
    tools = _tool_map()
    assert tools["wallet_paid_fetch"].annotations.readOnlyHint is False
    assert tools["wallet_status"].annotations.readOnlyHint is True
    assert tools["wallet_discover"].annotations.readOnlyHint is True
    assert "the mandate is the approval" in tools["wallet_paid_fetch"].description
    assert "quote_only" in tools["wallet_paid_fetch"].description


def test_paid_fetch_forwards_the_callers_credential_and_mints_a_key(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "paid": True,
                "purchase_id": "p1",
                "amount_usd": "0.25",
                "merchant": {"origin": "https://merchant.test"},
                "status": 200,
                "headers": {},
                "body_base64": base64.b64encode(("x" * (300 * 1024)).encode()).decode(),
                "truncated": False,
                "state": "signed",
                "response_available": True,
                "delivered": True,
            },
        )

    out = _call(
        "wallet_paid_fetch",
        monkeypatch,
        handler,
        url="https://merchant.test/data",
        max_amount_usd="0.5",
        purpose="buy",
        expected_deliverable="json",
        body='{"q": "café"}',
        headers={"accept": "application/json"},
    )
    request = seen[0]
    sent = json.loads(request.content)
    assert request.url.path == "/api/v1/wallet/purchases"
    assert request.headers["authorization"] == "Bearer caller-token"
    assert base64.b64decode(sent["body_base64"]).decode() == '{"q": "café"}'
    assert sent["quote_only"] is False and sent["headers"] == {"accept": "application/json"}
    assert out["idempotency_key"] == sent["idempotency_key"] and len(out["idempotency_key"]) >= 32
    assert out["body_truncated_for_model"] is True
    assert len(out["body"]) < 300 * 1024


def test_paid_fetch_returns_a_refusal_with_its_key(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"error": "mandate_exhausted"})

    out = _call(
        "wallet_paid_fetch",
        monkeypatch,
        handler,
        url="https://merchant.test/data",
        max_amount_usd="0.5",
        purpose="buy",
        expected_deliverable="json",
        idempotency_key="k-1",
        quote_only=True,
    )
    assert out == {"error": "mandate_exhausted", "http_status": 402, "idempotency_key": "k-1"}


def test_status_and_discover_surface_refusal_codes(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": {"code": "wallet_requires_agent"}})

    assert _call("wallet_status", monkeypatch, handler)["error"] == "wallet_requires_agent"
    assert _call("wallet_discover", monkeypatch, handler, query="weather")["error"] == "wallet_requires_agent"


def test_discover_sends_query_price_and_limit(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"network": "eip155:84532", "services": [], "catalog_synced_at": None})

    out = _call("wallet_discover", monkeypatch, handler, query="weather", max_price_usd="0.05", limit=5)
    assert dict(seen[0].url.params) == {"query": "weather", "max_price_usd": "0.05", "limit": "5"}
    assert "wallet_paid_fetch" in out["note"]


def test_native_runner_exposes_one_ungated_purchase_tool():
    pytest.importorskip("mcp", reason="mcp package not installed")
    from cli.mcp import server as stdio_server

    stdio = {t.name for t in asyncio.run(stdio_server.mcp.list_tools())}
    assert not {n for n in stdio if "wallet" in n or "paid_fetch" in n}
    purchase_tools = [name for name in runner._MANDATE_AUTHORIZED_TOOLS if name.endswith("paid_fetch")]
    assert purchase_tools == ["mcp__agnes-wallet__paid_fetch"]
    assert runner._tool_runs_ungated("mcp__agnes-wallet__paid_fetch")
    assert not runner._tool_runs_ungated("mcp__agnes__wallet_paid_fetch")


GUIDANCE_SENTENCES = (
    "a resource that is not behind a paywall comes back unpaid either way.",
    "If the merchant documents a free preview of the answer, use that before buying.",
)


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_both_runtimes_carry_the_same_purchase_guidance():
    from app.api import mcp_http

    tool = _tool_map()["wallet_paid_fetch"]
    wire = _flat(tool.description)
    full_docstring = _flat(mcp_http.mcp._tool_manager.get_tool("wallet_paid_fetch").fn.__doc__)
    native_description = _flat(runner._PAID_FETCH_DESCRIPTION)
    guidance = _flat(runner.PAID_FETCH_GUIDANCE)
    assert len(tool.description) <= 500
    for essential in ("Spending Mandate", "no prompt", "quote_only", "refusal", "idempotency_key"):
        assert essential in wire
    assert guidance in full_docstring
    assert guidance in native_description
    for sentence in GUIDANCE_SENTENCES:
        assert sentence.lower() in full_docstring.lower()
        assert sentence.lower() in native_description.lower()


@pytest.mark.parametrize(
    "tool,status,kwargs,patched,expected",
    [
        (
            "wallet_paid_fetch",
            200,
            dict(url="https://m.example/x", max_amount_usd="0.1", purpose="p", expected_deliverable="d"),
            "present_purchase",
            {"presented": True},
        ),
        ("wallet_status", 403, {}, "wallet_error", {"errored": True}),
        ("wallet_discover", 403, dict(query="w"), "wallet_error", {"errored": True}),
    ],
)
def test_mcp_tools_present_through_the_runners_public_helpers(monkeypatch, tool, status, kwargs, patched, expected):
    monkeypatch.setattr(runner, patched, lambda *a, **k: expected)
    out = _call(tool, monkeypatch, lambda request: httpx.Response(status, json={}), **kwargs)
    assert out == expected


@pytest.mark.parametrize("given,sent", [(500, "100"), (0, "1"), (-3, "1"), (7, "7")])
def test_discover_clamps_limit_to_the_catalog_range(monkeypatch, given, sent):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"services": []})

    _call("wallet_discover", monkeypatch, handler, query="w", limit=given)
    assert seen[0].url.params["limit"] == sent


def test_validation_error_list_detail_maps_to_invalid_request():
    detail = [{"loc": ["query", "limit"], "msg": "bad", "type": "x"}]
    out = runner.wallet_error(422, {"detail": detail})
    assert out["error"] == "invalid_request"
    assert out["http_status"] == 422


def test_mcp_paid_fetch_surfaces_a_replay_refusal_and_the_quote_key(monkeypatch):
    kwargs = dict(
        url="https://merchant.test/data",
        max_amount_usd="0.5",
        purpose="buy",
        expected_deliverable="json",
        idempotency_key="k-m",
    )
    replay = _call(
        "wallet_paid_fetch",
        monkeypatch,
        lambda request: httpx.Response(
            200, json={"paid": True, "delivered": True, "status": 200, "refusal": "wallet_frozen"}
        ),
        **kwargs,
    )
    assert replay["refusal"] == "wallet_frozen" and "not re-sent: wallet_frozen" in replay["note"]
    quote = _call(
        "wallet_paid_fetch",
        monkeypatch,
        lambda request: httpx.Response(200, json={"quoted": True, "amount_usd": "0.25"}),
        quote_only=True,
        **kwargs,
    )
    assert quote["idempotency_key"] == "k-m"


def test_agent_wallet_tools_carry_human_titles():
    tools = _tool_map()
    assert tools["wallet_discover"].annotations.title == "Search Paid Services (x402 Catalog)"
    assert tools["wallet_paid_fetch"].annotations.title == "Buy With Company Wallet"
    assert tools["wallet_status"].annotations.title == "Check My Spending Budget"
