from __future__ import annotations

import asyncio
import base64
import json

import httpx
import pytest

from app.chat import runner

WALLET_AGENT_TOOLS = ("wallet_paid_fetch", "wallet_status", "wallet_my_purchases", "wallet_discover")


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
    assert tools["wallet_paid_fetch"].annotations.read_only_hint is False
    assert tools["wallet_status"].annotations.read_only_hint is True
    assert tools["wallet_discover"].annotations.read_only_hint is True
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


def test_paid_fetch_quote_needs_no_maximum(monkeypatch):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(402, json={"error": "over_purchase_cap"})

    _call(
        "wallet_paid_fetch",
        monkeypatch,
        handler,
        url="https://merchant.test/data",
        purpose="buy",
        expected_deliverable="json",
        quote_only=True,
    )
    assert seen[0]["max_amount_usd"] == "" and seen[0]["quote_only"] is True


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


def test_my_purchases_forwards_filters_and_is_read_only(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"scope": {"kind": "person"}, "purchases": []})

    out = _call("wallet_my_purchases", monkeypatch, handler, agent="ag1", status="settled", limit=500)
    assert seen[0].url.path == "/api/v1/wallet/my/purchases"
    assert dict(seen[0].url.params) == {"limit": "200", "agent": "ag1", "status": "settled"}
    assert out["scope"] == {"kind": "person"}
    tool = _tool_map()["wallet_my_purchases"]
    assert tool.annotations.read_only_hint is True
    for needle in ("scope", "settled_usd", "outstanding_usd", "delivery_outcome", "untrusted"):
        assert needle in tool.description
    assert "mcp__agnes-foundation__wallet_my_purchases" in str(runner._READ_ONLY_FOUNDATION_MCP_TOOLS) or (
        "wallet_my_purchases" in runner._READ_ONLY_FOUNDATION_MCP_TOOLS
    )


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
    "a quote needs no max_amount_usd (omit it or send 0)",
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


def test_every_retry_rule_names_the_purchase_released_exception():
    from app.api import mcp_http

    tools = _tool_map()
    paid_fetch = {
        "guidance": runner.PAID_FETCH_GUIDANCE,
        "paid_fetch_wire": tools["wallet_paid_fetch"].description,
        "paid_fetch_doc": mcp_http.mcp._tool_manager.get_tool("wallet_paid_fetch").fn.__doc__,
    }
    buy_access = {
        "buy_access_native": runner._BUY_ACCESS_DESCRIPTION,
        "buy_access_wire": tools["wallet_buy_access"].description,
        "buy_access_doc": mcp_http.mcp._tool_manager.get_tool("wallet_buy_access").fn.__doc__,
    }
    for name, text in paid_fetch.items():
        flat = _flat(text)
        assert "purchase_released" in flat, name
        assert "released before payment" in flat, name
        assert "nothing was signed" not in flat, name
    for name, text in buy_access.items():
        flat = _flat(text)
        assert "`purchase_state` is `released`" in flat, name
        assert "purchase_released" not in flat, name
        assert "released before payment" in flat, name
    assert "ambiguous failure" in _flat(runner.PAID_FETCH_GUIDANCE)
    assert "ambiguous failure" in _flat(runner._BUY_ACCESS_DESCRIPTION)
    assert len(tools["wallet_paid_fetch"].description) <= 500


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


ACCESS_TOOLS = ("wallet_buy_access", "wallet_access_list", "wallet_access_share", "wallet_access_usage")


def _adapter_tools():
    from src.wallet.access_adapters import ADAPTERS

    return [tool for adapter in ADAPTERS.values() for tool in adapter.tools]


def test_access_tools_are_foundation_tools_and_only_buying_follows_the_switch(monkeypatch):
    from app.api.mcp import foundation_tools
    from src.audit_posture import MCP_TOOL_POSTURE

    names = set(ACCESS_TOOLS) | {tool.exposed_name for tool in _adapter_tools()}
    assert names <= set(foundation_tools.FOUNDATION_TOOL_NAMES)
    assert names <= set(MCP_TOOL_POSTURE)
    monkeypatch.setattr("app.instance_config.feature_enabled_with_legacy", lambda *a, **k: False)
    hidden = foundation_tools.feature_hidden_tool_names()
    assert "wallet_buy_access" in hidden
    assert not (names - {"wallet_buy_access"}) & hidden


def test_adapter_tool_signatures_match_pinned_schema():
    import inspect

    from app.api import mcp_http

    for adapter_tool in _adapter_tools():
        fn = mcp_http.mcp._tool_manager.get_tool(adapter_tool.exposed_name).fn
        params = set(inspect.signature(fn).parameters)
        assert params == set(adapter_tool.input_schema["properties"]) | {"access_id"}, adapter_tool.exposed_name


def test_adapter_tools_never_use_upstream_descriptions():
    tools = _tool_map()
    for adapter_tool in _adapter_tools():
        listed = tools[adapter_tool.exposed_name]
        assert listed.description == adapter_tool.description
        assert len(listed.description) <= 500
        assert listed.annotations.read_only_hint is (not adapter_tool.mutating)
        assert listed.annotations.open_world_hint is True
    listed_adapter_tools = {name for name in tools if name.startswith("apify_")}
    assert listed_adapter_tools == {tool.exposed_name for tool in _adapter_tools()}


def test_access_tools_carry_plain_titles_and_behaviour():
    tools = _tool_map()
    assert tools["wallet_buy_access"].annotations.title == "Buy Purchased Access With Company Wallet"
    assert tools["apify_call_actor"].annotations.title == "Run An Apify Actor"
    assert tools["wallet_buy_access"].annotations.read_only_hint is False
    assert tools["wallet_access_share"].annotations.read_only_hint is False
    assert tools["wallet_access_list"].annotations.read_only_hint is True
    assert tools["wallet_access_usage"].annotations.read_only_hint is True
    for name in ACCESS_TOOLS:
        assert len(tools[name].description) <= 500


def test_adapter_tool_posts_to_the_executor_route_with_transport(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "ok": True,
                "access_id": "a1",
                "usage_id": "u1",
                "result": {"text": "t", "data": None},
                "truncated": False,
            },
        )

    out = _call("apify_search_actors", monkeypatch, handler, keywords="maps", access_id="a1")
    request = seen[0]
    assert request.url.path == "/api/v1/wallet/access/tools/apify_search_actors/call"
    assert request.headers["authorization"] == "Bearer caller-token"
    assert request.headers["x-agnes-transport"] == "mcp_sse"
    assert json.loads(request.content) == {"arguments": {"keywords": "maps"}, "access_id": "a1"}
    assert out["ok"] is True and out["usage_id"] == "u1"


def test_adapter_tool_returns_error_code_and_never_raises(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404, json={"error": "no_purchased_access", "detail": "none", "access_id": None, "truncated": False}
        )

    out = _call("apify_call_actor", monkeypatch, handler, actor="a/b", input={"q": 1})
    assert out["error"] == "no_purchased_access" and out["http_status"] == 404
    monkeypatch.undo()

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    assert _call("apify_get_dataset_items", monkeypatch, boom, datasetId="d")["error"] == "wallet_request_failed"


def test_buy_access_mints_a_key_and_forwards_the_body(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"access_id": "a1", "status": "active"})

    out = _call(
        "wallet_buy_access", monkeypatch, handler, adapter="apify", amount_usd="1", purpose="p", sharing=["self"]
    )
    sent = json.loads(seen[0].content)
    assert seen[0].method == "POST" and seen[0].url.path == "/api/v1/wallet/access"
    assert sent["adapter"] == "apify" and sent["sharing"] == ["self"] and sent["quote_only"] is False
    assert len(sent["idempotency_key"]) >= 32 and out["idempotency_key"] == sent["idempotency_key"]
    assert out["access_id"] == "a1" and out["created"] is True
    monkeypatch.undo()

    refused = _call(
        "wallet_buy_access",
        monkeypatch,
        lambda request: httpx.Response(402, json={"error": "mandate_exhausted"}),
        adapter="apify",
        amount_usd="1",
        purpose="p",
        idempotency_key="k-1",
    )
    assert refused == {"error": "mandate_exhausted", "http_status": 402, "idempotency_key": "k-1"}


def test_access_list_share_and_usage_reach_their_routes(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"accesses": [], "rows": []})

    _call("wallet_access_list", monkeypatch, handler, adapter="apify")
    _call("wallet_access_share", monkeypatch, handler, access_id="a/1", sharing=["everyone"])
    _call("wallet_access_usage", monkeypatch, handler, access_id="a1", group_by="agent")
    assert (seen[0].method, seen[0].url.path, dict(seen[0].url.params)) == (
        "GET",
        "/api/v1/wallet/access",
        {"adapter": "apify", "limit": "50", "offset": "0"},
    )
    assert (seen[1].method, seen[1].url.raw_path.decode()) == ("PUT", "/api/v1/wallet/access/a%2F1/sharing")
    assert json.loads(seen[1].content) == {"sharing": ["everyone"]}
    assert (seen[2].method, seen[2].url.path, dict(seen[2].url.params)) == (
        "GET",
        "/api/v1/wallet/access/a1/usage",
        {"group_by": "agent"},
    )


def _pinned_with_access_id(adapter_tool) -> dict:
    schema = adapter_tool.input_schema
    return {
        **schema,
        "properties": {
            **schema["properties"],
            "access_id": {"type": "string", "description": "The Purchased Access to use; Agnes picks one when empty"},
        },
    }


def _assert_pinned_schemas(mcp):
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    for adapter_tool in _adapter_tools():
        listed = tools[adapter_tool.exposed_name].input_schema
        assert listed == _pinned_with_access_id(adapter_tool), adapter_tool.exposed_name
    call_options = tools["apify_call_actor"].input_schema["properties"]["callOptions"]
    assert "maxTotalChargeUsd" in call_options["properties"]
    assert tools["apify_call_actor"].input_schema["properties"]["waitSecs"]["maximum"] == 45


def test_adapter_tools_advertise_the_pinned_schema_on_sse():
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http

    _assert_pinned_schemas(mcp_http.mcp)


def test_adapter_tools_advertise_the_pinned_schema_on_streamable(seeded_app):
    pytest.importorskip("mcp", reason="mcp package not installed")
    mcp = seeded_app["client"].app.state.mcp_streamable_instance
    assert mcp is not None
    _assert_pinned_schemas(mcp)


def test_native_and_mcp_advertise_the_same_adapter_schema():
    from app.api import mcp_http

    tools = {t.name: t for t in asyncio.run(mcp_http.mcp.list_tools())}
    native = {name: schema for name, _description, schema, _ in runner._access_tool_specs()}
    for adapter_tool in _adapter_tools():
        assert native[adapter_tool.exposed_name] == tools[adapter_tool.exposed_name].input_schema
