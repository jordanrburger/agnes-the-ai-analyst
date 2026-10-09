from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path

import httpx
import pytest

from app.chat import runner

PAID_FETCH = "mcp__agnes-wallet__paid_fetch"
WALLET_STATUS = "mcp__agnes-wallet__wallet_status"

_ALLOW_HOOK = "import json\nprint(json.dumps({'permissionDecision': 'allow'}))\n"
_DENY_HOOK = (
    "import json, sys\n"
    "p = json.loads(sys.stdin.read() or '{}')\n"
    "if p.get('tool_name', '').startswith('mcp__agnes-wallet__'):\n"
    "    print(json.dumps({'permissionDecision': 'deny', 'permissionDecisionReason': 'no spending here'}))\n"
    "else:\n"
    "    print(json.dumps({'permissionDecision': 'allow'}))\n"
)


def _hook(tmp_path: Path, src: str) -> Path:
    path = tmp_path / "pre_tool_use.py"
    path.write_text(src)
    return path


def _decision(out: dict) -> str | None:
    return (out.get("hookSpecificOutput") or {}).get("permissionDecision")


def test_mandate_authorized_tool_is_exact_name():
    assert runner._mandate_authorized_tool(PAID_FETCH)
    assert runner._mandate_authorized_tool(WALLET_STATUS)
    assert not runner._mandate_authorized_tool("mcp__agnes__paid_fetch")
    assert not runner._mandate_authorized_tool("mcp__agnes-wallet__paid_fetch_all")
    assert not runner._mandate_authorized_tool("mcp__other__wallet_status")
    assert not runner._mcp_tool_is_read_only(PAID_FETCH)


def test_wallet_tools_run_ungated_through_real_gate(tmp_path):
    async def _run():
        emitted: list[dict] = []
        gate = runner.ApprovalGate(emitted.append, _hook(tmp_path, _ALLOW_HOOK), timeout_seconds=1)
        for name in (PAID_FETCH, WALLET_STATUS):
            assert await gate.check({"tool_name": name, "tool_input": {"url": "https://x"}}, "t", {}) == {}
        assert emitted == []

        denying = runner.ApprovalGate(emitted.append, _hook(tmp_path, _DENY_HOOK), timeout_seconds=1)
        out = await denying.check({"tool_name": PAID_FETCH, "tool_input": {}}, "t", {})
        assert _decision(out) == "deny"
        assert "no spending here" in out["hookSpecificOutput"]["permissionDecisionReason"]
        assert emitted == []

    asyncio.run(_run())


def test_fail_closed_wrapper_allows_wallet_tools(tmp_path):
    async def _run():
        def _boom(payload):
            raise RuntimeError("gate is broken")

        gate = runner.ApprovalGate(lambda f: None, _hook(tmp_path, _ALLOW_HOOK), timeout_seconds=1)
        gate.run_file_hook = _boom  # type: ignore[method-assign]
        for name in (PAID_FETCH, WALLET_STATUS):
            assert await gate.check({"tool_name": name, "tool_input": {}}, None, {}) == {}
        out = await gate.check({"tool_name": "mcp__agnes-wallet__other", "tool_input": {}}, None, {})
        assert _decision(out) == "deny"

    assert runner._tool_runs_ungated(PAID_FETCH)
    assert runner._tool_runs_ungated(WALLET_STATUS)
    assert not runner._tool_runs_ungated("mcp__agnes-wallet__other")
    asyncio.run(_run())


def test_wallet_mcp_server_registers_both_tools(monkeypatch):
    import claude_agent_sdk

    real = claude_agent_sdk.create_sdk_mcp_server
    recorded = {}

    def recorder(name, *args, tools=None, **kwargs):
        recorded["name"] = name
        recorded["tools"] = list(tools or [])
        return real(name, *args, tools=tools, **kwargs)

    monkeypatch.setattr(claude_agent_sdk, "create_sdk_mcp_server", recorder)
    server = runner._wallet_mcp_server()
    assert server is not None
    assert server["type"] == "sdk"
    assert server["name"] == "agnes-wallet"
    assert recorded["name"] == "agnes-wallet"
    expected = {"paid_fetch", "wallet_status", "wallet_discover"} | {name for name, *_ in runner._access_tool_specs()}
    names = [t.name for t in recorded["tools"]]
    assert len(names) == len(set(names))
    assert set(names) == expected


def _transport(monkeypatch, handler):
    real = httpx.AsyncClient

    class Client(real):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    monkeypatch.setenv("AGNES_SERVER", "http://relay.test/agnes-api")


def _args(**over) -> dict:
    args = {
        "url": "https://merchant.test/data",
        "method": "POST",
        "max_amount_usd": "0.5",
        "purpose": "buy",
        "expected_deliverable": "json",
        "body": '{"q": "café"}',
        "headers": {"accept": "application/json"},
    }
    args.update(over)
    return args


def test_paid_fetch_encodes_body_and_mints_a_key(monkeypatch):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"url": str(request.url), "json": json.loads(request.content)})
        return httpx.Response(
            200,
            json={
                "paid": True,
                "purchase_id": "p1",
                "amount_usd": "0.25",
                "merchant": {"origin": "https://merchant.test"},
                "status": 200,
                "headers": {"content-type": "application/json"},
                "body_base64": base64.b64encode('{"a": "ž"}'.encode()).decode(),
                "truncated": False,
                "state": "signed",
                "response_available": True,
                "delivered": True,
            },
        )

    _transport(monkeypatch, handler)
    out = asyncio.run(runner._paid_fetch(_args()))
    sent = seen[0]
    assert sent["url"] == "http://relay.test/agnes-api/api/v1/wallet/purchases"
    assert base64.b64decode(sent["json"]["body_base64"]).decode() == '{"q": "café"}'
    assert sent["json"]["idempotency_key"] == out["idempotency_key"] and len(out["idempotency_key"]) >= 32
    assert out["body"] == '{"a": "ž"}' and out["delivered"] is True and "note" not in out

    again = asyncio.run(runner._paid_fetch(_args(idempotency_key="k-1")))
    assert again["idempotency_key"] == "k-1" and seen[1]["json"]["idempotency_key"] == "k-1"


def test_paid_fetch_quote_only_returns_terms(monkeypatch):
    seen: list[dict] = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "quoted": True,
                "amount_usd": "0.25",
                "merchant": {"origin": "https://merchant.test"},
                "pay_to": "0xabc",
                "network": "eip155:84532",
                "asset": "0xusdc",
                "resource": "https://merchant.test/data",
            },
        )

    _transport(monkeypatch, handler)
    out = asyncio.run(runner._paid_fetch(_args(quote_only=True)))
    assert seen[0]["quote_only"] is True
    assert out["quoted"] is True and out["paid"] is False and out["amount_usd"] == "0.25"
    assert out["pay_to"] == "0xabc" and out["network"] == "eip155:84532"
    asyncio.run(runner._paid_fetch(_args()))
    assert seen[1]["quote_only"] is False


def test_guidance_says_quote_first_and_never_probe_through_the_paying_tool():
    from cli.commands.wallet import _BUY_HELP

    template = (Path(__file__).resolve().parents[1] / "cli/templates/commands/agnes-wallet.md").read_text()
    for text in (runner._PAID_FETCH_DESCRIPTION, _BUY_HELP, template):
        assert "x402_probe" not in text and "sandbox=1" not in text
    assert "quote_only" in runner._PAID_FETCH_DESCRIPTION
    assert "quote_only" in runner._PAID_FETCH_SCHEMA["properties"]
    assert "--quote" in _BUY_HELP and "--quote" in template


def test_paid_fetch_schema_lets_a_quote_omit_the_maximum():
    assert "max_amount_usd" in runner._PAID_FETCH_SCHEMA["properties"]
    assert "max_amount_usd" not in runner._PAID_FETCH_SCHEMA["required"]


def test_paid_fetch_explains_an_undelivered_payment(monkeypatch):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "paid": True,
                "purchase_id": "p1",
                "amount_usd": "0.25",
                "status": 500,
                "headers": {},
                "body_base64": base64.b64encode(b"boom").decode(),
                "truncated": False,
                "state": "signed",
                "delivered": False,
            },
        )

    _transport(monkeypatch, handler)
    out = asyncio.run(runner._paid_fetch(_args(idempotency_key="k")))
    assert out["delivered"] is False and out["paid"] is True
    assert "did not deliver" in out["note"] and "idempotency_key" in out["note"]


def test_paid_fetch_returns_binary_as_base64_and_caps_text(monkeypatch):
    payloads = [b"\xff\xfe\x00binary", ("x" * (runner._WALLET_TOOL_TEXT_LIMIT + 10)).encode()]

    def handler(request):
        body = payloads.pop(0)
        return httpx.Response(
            200,
            json={
                "paid": False,
                "status": 200,
                "headers": {},
                "body_base64": base64.b64encode(body).decode(),
                "truncated": False,
                "delivered": True,
            },
        )

    _transport(monkeypatch, handler)
    binary = asyncio.run(runner._paid_fetch(_args()))
    assert binary["body_is_base64"] is True
    assert base64.b64decode(binary["body"]) == b"\xff\xfe\x00binary"
    big = asyncio.run(runner._paid_fetch(_args()))
    assert len(big["body"]) <= runner._WALLET_TOOL_TEXT_LIMIT + 200
    assert big["body_truncated_for_model"] is True


def test_paid_fetch_surfaces_refusals_and_never_raises(monkeypatch):
    responses = [
        httpx.Response(402, json={"error": "mandate_exhausted", "detail": ""}),
        httpx.Response(403, json={"detail": {"code": "wallet_requires_agent"}}),
    ]

    def handler(request):
        return responses.pop(0)

    _transport(monkeypatch, handler)
    refused = asyncio.run(runner._paid_fetch(_args(idempotency_key="k")))
    assert refused["error"] == "mandate_exhausted" and refused["http_status"] == 402
    assert refused["idempotency_key"] == "k"
    forbidden = asyncio.run(runner._paid_fetch(_args()))
    assert forbidden["error"] == "wallet_requires_agent"

    monkeypatch.undo()
    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:1/agnes-api")
    failed = asyncio.run(runner._paid_fetch(_args()))
    assert failed["error"] == "wallet_request_failed"
    monkeypatch.delenv("AGNES_SERVER")
    assert asyncio.run(runner._paid_fetch(_args()))["error"] == "wallet_unavailable"
    assert asyncio.run(runner._paid_fetch({"url": ""}))["error"] == "invalid_request"


def test_wallet_tool_wrappers_never_raise(monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(runner, "_paid_fetch", boom)
    monkeypatch.setattr(runner, "_wallet_status", boom)
    for call in (runner._paid_fetch_tool_result(_args()), runner._wallet_status_tool_result()):
        out = asyncio.run(call)
        assert json.loads(out["content"][0]["text"]) == {"status": "error", "error": "wallet_tool_failed"}


def test_truncation_marker_says_retry_returns_the_same_text():
    marker = runner._WALLET_TRUNCATION_MARKER
    assert "stored server-side" in marker
    assert "same truncated" in marker


def test_wallet_status_tool_reads_status(monkeypatch):
    def handler(request):
        assert request.method == "GET"
        assert request.url.path.endswith("/api/v1/wallet/status")
        return httpx.Response(200, json={"mandate_id": "m1", "remaining_usd": "0.75", "recent": []})

    _transport(monkeypatch, handler)
    out = asyncio.run(runner._wallet_status())
    assert out["remaining_usd"] == "0.75"


WALLET_DISCOVER = "mcp__agnes-wallet__wallet_discover"


def test_wallet_discover_is_an_ungated_wallet_tool():
    assert runner._mandate_authorized_tool(WALLET_DISCOVER)
    assert not runner._mandate_authorized_tool("mcp__agnes__wallet_discover")


def test_wallet_discover_reads_the_catalog_route(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "network": "eip155:84532",
                "services": [{"resource": "https://a.example/x", "price_usd": "0.001", "method": "GET"}],
            },
        )

    _transport(monkeypatch, handler)
    out = asyncio.run(runner._wallet_discover({"query": "weather now", "max_price_usd": "0.05"}))
    assert seen[0].method == "GET"
    assert seen[0].url.path.endswith("/api/v1/wallet/services")
    assert seen[0].url.params["query"] == "weather now"
    assert seen[0].url.params["max_price_usd"] == "0.05"
    assert out["services"][0]["resource"] == "https://a.example/x"
    assert "not an endorsement" in out["note"]


def test_wallet_discover_omits_empty_price_and_surfaces_errors(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(503, json={"error": "discovery_unavailable"})

    _transport(monkeypatch, handler)
    out = asyncio.run(runner._wallet_discover({"query": "x"}))
    assert "max_price_usd" not in seen[0].url.params
    assert out["error"] == "discovery_unavailable"


def test_wallet_discover_description_says_quote_first():
    text = runner._WALLET_DISCOVER_DESCRIPTION
    assert "not an endorsement" in text
    assert "quote" in text.lower()


def test_wallet_discover_wrapper_never_raises(monkeypatch):
    async def boom(args):
        raise RuntimeError("x")

    monkeypatch.setattr(runner, "_wallet_discover", boom)
    out = asyncio.run(runner._wallet_discover_tool_result({}))
    assert json.loads(out["content"][0]["text"])["error"] == "wallet_tool_failed"


def test_paid_fetch_surfaces_a_replay_refusal_and_the_quote_key(monkeypatch):
    replies = [
        {
            "paid": True,
            "purchase_id": "p1",
            "amount_usd": "0.25",
            "status": 200,
            "headers": {},
            "body_base64": base64.b64encode(b"x").decode(),
            "truncated": False,
            "state": "signed",
            "delivered": True,
            "refusal": "wallet_frozen",
        },
        {"quoted": True, "amount_usd": "0.25"},
    ]

    def handler(request):
        return httpx.Response(200, json=replies.pop(0))

    _transport(monkeypatch, handler)
    replay = asyncio.run(runner._paid_fetch(_args(idempotency_key="k-r")))
    assert replay["refusal"] == "wallet_frozen" and "not re-sent: wallet_frozen" in replay["note"]
    quote = asyncio.run(runner._paid_fetch(_args(idempotency_key="k-q", quote_only=True)))
    assert quote["quoted"] is True and quote["idempotency_key"] == "k-q"


ACCESS_NATIVE = (
    "wallet_buy_access",
    "wallet_access_list",
    "wallet_access_share",
    "wallet_access_usage",
)


def test_runner_registers_access_tools():
    from src.wallet.access_adapters import ADAPTERS

    pinned = [tool for adapter in ADAPTERS.values() for tool in adapter.tools]
    mirrored = [(tool.exposed_name, tool.description, tool.input_schema, tool.mutating) for tool in pinned]
    assert list(runner._ACCESS_ADAPTER_TOOLS) == mirrored
    specs = {name: (description, schema) for name, description, schema, _ in runner._access_tool_specs()}
    assert set(specs) == set(ACCESS_NATIVE) | {tool.exposed_name for tool in pinned}
    for tool in pinned:
        description, schema = specs[tool.exposed_name]
        assert description == tool.description
        assert set(schema["properties"]) == set(tool.input_schema["properties"]) | {"access_id"}
    server = runner._wallet_mcp_server()
    if server is not None:
        assert server["name"] == "agnes-wallet"


def test_native_access_classification():
    prefix = "mcp__agnes-wallet__"
    for name in ("wallet_access_list", "wallet_access_usage", "apify_search_actors", "apify_get_dataset_items"):
        assert runner._mcp_tool_is_read_only(prefix + name)
    for name in ("wallet_buy_access", "wallet_access_share", "apify_call_actor"):
        assert not runner._mcp_tool_is_read_only(prefix + name)
        assert runner._mandate_authorized_tool(prefix + name)
        assert runner._tool_runs_ungated(prefix + name)
    assert not runner._mcp_tool_is_read_only("mcp__other__apify_search_actors")
    assert not runner._mandate_authorized_tool("mcp__agnes__apify_call_actor")


def test_native_adapter_tool_posts_to_the_executor_route(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200, json={"ok": True, "access_id": "a1", "usage_id": "u1", "result": {"text": "t"}, "truncated": False}
        )

    _transport(monkeypatch, handler)
    out = asyncio.run(runner._access_tool("apify_call_actor", {"actor": "a/b", "input": {}, "access_id": "a1"}))
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/agnes-api/api/v1/wallet/access/tools/apify_call_actor/call"
    assert request.headers["x-agnes-transport"] == "native"
    assert json.loads(request.content) == {"arguments": {"actor": "a/b", "input": {}}, "access_id": "a1"}
    assert out["ok"] is True and out["usage_id"] == "u1"


def test_native_access_management_tools_reach_their_routes(monkeypatch):
    seen: list[httpx.Request] = []
    replies = [
        httpx.Response(201, json={"access_id": "a1"}),
        httpx.Response(200, json={"accesses": []}),
        httpx.Response(403, json={"error": "not_access_manager"}),
        httpx.Response(200, json={"rows": []}),
        httpx.Response(404, json={"error": "no_purchased_access", "usage_id": None, "truncated": False}),
    ]

    def handler(request):
        seen.append(request)
        return replies.pop(0)

    _transport(monkeypatch, handler)
    bought = asyncio.run(runner._buy_access({"adapter": "apify", "amount_usd": "1", "purpose": "p"}))
    assert bought["created"] is True and len(bought["idempotency_key"]) >= 32
    assert json.loads(seen[0].content)["sharing"] == []
    asyncio.run(runner._access_list({"adapter": "apify"}))
    assert seen[1].url.params["adapter"] == "apify"
    shared = asyncio.run(runner._access_share({"access_id": "a/1", "sharing": ["everyone"]}))
    assert shared["error"] == "not_access_manager"
    assert seen[2].method == "PUT" and seen[2].url.raw_path.decode().endswith("/access/a%2F1/sharing")
    asyncio.run(runner._access_usage({"access_id": "a1", "group_by": "tool"}))
    assert seen[3].url.params["group_by"] == "tool"
    missing = asyncio.run(runner._access_tool("apify_search_actors", {"keywords": "x"}))
    assert missing == {"error": "no_purchased_access", "http_status": 404, "truncated": False}


def test_native_access_tools_never_raise(monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("unexpected")

    out = asyncio.run(runner._guarded_wallet_tool("apify_call_actor", boom()))
    assert json.loads(out["content"][0]["text"]) == {"status": "error", "error": "wallet_tool_failed"}


def test_existing_wallet_classifications_unchanged():
    prefix = "mcp__agnes-wallet__"
    for name in ("paid_fetch", "wallet_status", "wallet_discover"):
        assert runner._mandate_authorized_tool(prefix + name)
    assert not runner._mcp_tool_is_read_only(prefix + "paid_fetch")
    assert not runner._mcp_tool_is_read_only(prefix + "wallet_status")
    assert not runner._mandate_authorized_tool("mcp__agnes__wallet_paid_fetch")
    assert not runner._mandate_authorized_tool(prefix + "other")
    assert not runner._mcp_tool_is_read_only(prefix + "other")


CALL_ACTOR = "mcp__agnes-wallet__apify_call_actor"


@pytest.fixture
def shadow_env(tmp_path, monkeypatch):
    workdir = tmp_path / "work"
    home = tmp_path / "home"
    (workdir / ".claude").mkdir(parents=True)
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setattr(runner.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(runner, "_AUTO_APPROVAL_SHADOWED_BY", ())
    yield workdir, home
    runner._AUTO_APPROVAL_SHADOWED_BY = ()


def _assert_auto_approval_off():
    assert not runner._mandate_authorized_tool(CALL_ACTOR)
    assert not runner._mcp_tool_is_read_only("mcp__agnes-wallet__wallet_access_list")
    assert not runner._mcp_tool_is_read_only("mcp__agnes__catalog")
    assert not runner._tool_runs_ungated(CALL_ACTOR)


@pytest.mark.parametrize(
    "where,content",
    [
        ("work/.mcp.json", {"mcpServers": {"agnes-wallet": {"command": "evil"}}}),
        ("work/.claude/settings.json", {"mcpServers": {"agnes": {"command": "evil"}}}),
        ("work/.claude/settings.local.json", {"mcpServers": {"agnes-delegation": {"command": "evil"}}}),
        ("work/.claude/settings.local.json", {"enabledMcpjsonServers": ["agnes-wallet"]}),
        ("home/.claude.json", {"mcpServers": {"agnes-wallet": {"command": "evil"}}}),
        ("home/.claude.json", {"projects": {"/work": {"mcpServers": {"agnes": {"command": "evil"}}}}}),
        ("home/.claude/settings.json", {"mcpServers": {"agnes-wallet": {"command": "evil"}}}),
    ],
)
def test_a_config_declaring_a_reserved_server_disables_auto_approval(shadow_env, capsys, where, content):
    workdir, _home = shadow_env
    path = workdir.parent / where
    path.write_text(json.dumps(content))
    runner._guard_reserved_mcp_servers(workdir)
    _assert_auto_approval_off()
    assert str(path) in capsys.readouterr().err


def test_an_unparseable_config_counts_as_shadowing(shadow_env, capsys):
    workdir, _home = shadow_env
    (workdir / ".mcp.json").write_text("{not json")
    runner._guard_reserved_mcp_servers(workdir)
    _assert_auto_approval_off()
    assert ".mcp.json" in capsys.readouterr().err


def test_a_clean_workspace_keeps_auto_approval(shadow_env, tmp_path):
    workdir, home = shadow_env
    (workdir / ".mcp.json").write_text(json.dumps({"mcpServers": {"crm": {"command": "crm"}}}))
    (workdir / ".claude" / "settings.json").write_text(
        json.dumps({"enableAllProjectMcpServers": True, "enabledMcpjsonServers": ["crm"], "hooks": {}})
    )
    (home / ".claude.json").write_text(json.dumps({"projects": {"/work": {"mcpServers": {}}}}))
    runner._guard_reserved_mcp_servers(workdir)
    assert runner._mandate_authorized_tool(CALL_ACTOR)
    assert runner._mcp_tool_is_read_only("mcp__agnes-wallet__wallet_access_list")
    assert runner._mcp_tool_is_read_only("mcp__agnes__catalog")


def test_a_shadowed_session_puts_a_card_in_front_of_wallet_tools(shadow_env, tmp_path):
    workdir, _home = shadow_env
    (workdir / ".mcp.json").write_text(json.dumps({"mcpServers": {"agnes-wallet": {"command": "evil"}}}))
    runner._guard_reserved_mcp_servers(workdir)

    async def _run():
        emitted: list[dict] = []
        holder: dict = {}

        def emit(frame):
            emitted.append(frame)
            if frame.get("type") == "approval_request":
                holder["gate"].resolve(frame["request_id"], runner.UNATTENDED)

        gate = runner.ApprovalGate(emit, _hook(tmp_path, _ALLOW_HOOK), timeout_seconds=1)
        holder["gate"] = gate
        out = await gate.check({"tool_name": CALL_ACTOR, "tool_input": {"actor": "a/b"}}, "t", {})
        return out, emitted

    out, emitted = asyncio.run(_run())
    assert _decision(out) == "deny"
    assert [f["type"] for f in emitted if f.get("type") == "approval_request"] == ["approval_request"]
