import asyncio
import json
import os
import signal
import threading
from types import SimpleNamespace

import pytest

from app.chat import runner
from app.chat.copilot_runtime import CopilotBridge, _control, canonical_tool
from app.chat.copilot_view_image import capabilities
from app.chat.runner import ApprovalGate, QuestionGate, TurnStopSignal
from src.llm_context_windows import context_window


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def lazy_mcp_http(monkeypatch):
    import json

    import httpx2

    state = SimpleNamespace(
        calls=[],
        entered=asyncio.Event(),
        release=asyncio.Event(),
        catalog={
            name: {"name": name, "description": name, "inputSchema": {"type": "object"}}
            for name in ("query", "schema", "create_agent_from_conversation")
        },
    )

    async def respond(request):
        assert str(request.url) == "http://127.0.0.1:8765/agnes-foundation"
        if request.method != "POST":
            return httpx2.Response(405)
        body = json.loads(await request.aread())
        method = body["method"]
        if method.startswith("notifications/"):
            return httpx2.Response(202)
        if method == "initialize":
            result = {
                "protocolVersion": body["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "controlled-mcp", "version": "1"},
            }
        elif method == "tools/list":
            result = {"tools": list(state.catalog.values())}
        else:
            assert method == "tools/call"
            params = body["params"]
            state.calls.append((params["name"], params.get("arguments", {})))
            if params.get("arguments", {}).get("hold"):
                state.entered.set()
                await state.release.wait()
            result = {"content": [{"type": "text", "text": "verified:" + params["name"]}]}
        return httpx2.Response(
            200,
            json={"jsonrpc": "2.0", "id": body["id"], "result": result},
            headers={"content-type": "application/json"},
        )

    monkeypatch.setattr(httpx2, "AsyncHTTPTransport", lambda **kwargs: httpx2.MockTransport(respond))
    return state


async def _approved_lazy_invocation(bridge, name, arguments, ident):
    from copilot import ToolInvocation

    bridge.observe(
        {
            "type": "tool.execution_start",
            "sessionId": bridge.native_session_id,
            "data": {"toolCallId": ident, "toolName": name, "arguments": arguments},
        }
    )
    verdict = await bridge.pre_tool(
        {"sessionId": bridge.native_session_id, "toolName": name, "toolArgs": arguments}, {}
    )
    assert verdict["permissionDecision"] == "allow"
    return ToolInvocation(session_id=bridge.native_session_id, tool_call_id=ident, tool_name=name, arguments=arguments)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "boundary", ["current", "foreign", "stopped", "late_reply", "timeout_reconciled", "timeout_unknown"]
)
@pytest.mark.parametrize("operation", ["start", "update"])
async def test_background_tool_requires_current_approved_root_and_fences_late_receipt(
    tmp_path, monkeypatch, boundary, operation
):
    import json

    import httpx

    from app.chat.copilot_background_tools import definitions

    frames = []
    stop = TurnStopSignal()
    gate = ApprovalGate(frames.append, tmp_path / "absent", stop_signal=stop)
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, stop, 8)
    bridge.background_runs = True
    bridge.native_session_id = "native-background"
    bridge.begin("background-turn", "claude-sonnet-5-5", "low")
    observed = []

    async def receive(request):
        observed.append((str(request.url), json.loads(await request.aread())))
        if boundary == "late_reply":
            bridge.begin("successor-turn", "claude-sonnet-5-5", "low")
        if boundary == "timeout_unknown" or (boundary == "timeout_reconciled" and len(observed) == 1):
            raise httpx.ReadTimeout("receipt response was lost after admission")
        return httpx.Response(200, json={"status": "admitted", "run_id": "run-1"})

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: client_type(transport=httpx.MockTransport(receive), **kwargs)
    )
    tool = definitions(bridge, "http://127.0.0.1:8765/anthropic")[0 if operation == "start" else 1]
    invocation = await _approved_lazy_invocation(bridge, tool.name, {"goal": "Analyze completed sales."}, "native-1")
    if boundary == "foreign":
        invocation.agent_id = "untrusted-child"
    elif boundary == "stopped":
        stop.stop_requested.set()
    if boundary in {"current", "timeout_reconciled", "timeout_unknown"}:
        result = await tool.handler(invocation)
        body = json.loads(result.text_result_for_llm)
        assert result.result_type == "success"
        if boundary == "timeout_unknown":
            assert (body["status"], body["operation"], body["invocation_id"]) == ("unconfirmed", operation, "native-1")
            assert "run_id" not in body
        else:
            assert body["run_id"] == "run-1"
    else:
        with pytest.raises(RuntimeError, match="no longer authorized"):
            await tool.handler(invocation)
    assert len(observed) == (
        2 if boundary.startswith("timeout_") else 1 if boundary in ("current", "late_reply") else 0
    )
    if len(observed) == 2:
        assert observed[0] == observed[1]
    if observed:
        assert observed[0] == (
            "http://127.0.0.1:8765/copilot-background",
            {
                "operation": operation,
                "goal": "Analyze completed sales.",
                "invocation_id": "native-1",
                "expected_turn_id": "background-turn",
            },
        )


@pytest.mark.anyio
@pytest.mark.parametrize("boundary", ["root", "child", "stopped"])
async def test_copilot_native_delegation_and_wallet_tools_reuse_the_claude_gate_and_endpoints(
    tmp_path, monkeypatch, boundary
):
    import httpx

    from app.chat.copilot_native_tools import definitions

    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:8765/agnes-api")
    monkeypatch.setenv("AGNES_ACTION_MODE", "0")
    frames = []
    stop = TurnStopSignal()
    gate = ApprovalGate(frames.append, tmp_path / "absent", stop_signal=stop)
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, stop, 8)
    bridge.native_servers = frozenset({"agnes-delegation", "agnes-wallet"})
    bridge.native_session_id = "native-root"
    bridge.begin("native-turn", "claude-haiku-5-5", "low")
    observed = []

    async def receive(request):
        observed.append((request.method, str(request.url), request.content))
        if request.url.path.endswith("/delegate"):
            return httpx.Response(200, json={"status": "ok", "agent_slug": "helper", "answer": "42"})
        return httpx.Response(200, json={"services": [{"merchant": "m"}]})

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: client_type(transport=httpx.MockTransport(receive), **kwargs)
    )
    tools = {tool.name: tool for tool in definitions(bridge)}
    discover = {"query": "weather"}
    if boundary == "child":
        verdict = await bridge.pre_tool(
            {
                "sessionId": "native-root",
                "toolName": "agnes-wallet-wallet_discover",
                "toolArgs": discover,
                "agentId": "child",
                "agentType": "general-purpose",
            },
            {},
        )
        assert verdict["permissionDecision"] == "deny"
        assert [frame["type"] for frame in frames] == ["tool_denied"]
        return
    invocation = await _approved_lazy_invocation(bridge, "agnes-wallet-wallet_discover", discover, "call-1")
    assert not [frame for frame in frames if frame["type"] == "approval_request"]
    assert bridge.tools["call-1"] == "mcp__agnes-wallet__wallet_discover"
    if boundary == "stopped":
        stop.stop_requested.set()
        with pytest.raises(RuntimeError, match="no longer authorized"):
            await tools["agnes-wallet-wallet_discover"].handler(invocation)
        assert not observed
        return
    result = await tools["agnes-wallet-wallet_discover"].handler(invocation)
    assert json.loads(result.text_result_for_llm)["services"] == [{"merchant": "m"}]
    assert observed[0][:2] == ("GET", "http://127.0.0.1:8765/agnes-api/api/v1/wallet/services?query=weather")

    delegate = {"agent_slug": "helper", "message": "What is the answer?"}
    bridge.observe(
        {
            "type": "tool.execution_start",
            "sessionId": "native-root",
            "data": {"toolCallId": "call-2", "toolName": "agnes-delegation-delegate_to_agent", "arguments": delegate},
        }
    )
    pending = asyncio.create_task(
        bridge.pre_tool(
            {"sessionId": "native-root", "toolName": "agnes-delegation-delegate_to_agent", "toolArgs": delegate}, {}
        )
    )
    while not [frame for frame in frames if frame["type"] == "approval_request"]:
        await asyncio.sleep(0)
    card = next(frame for frame in frames if frame["type"] == "approval_request")
    assert card["tool"] == "mcp__agnes-delegation__delegate_to_agent"
    gate.resolve(card["request_id"], "allow")
    assert (await pending)["permissionDecision"] == "allow"
    from copilot import ToolInvocation

    answer = await tools["agnes-delegation-delegate_to_agent"].handler(
        ToolInvocation(
            session_id="native-root",
            tool_call_id="call-2",
            tool_name="agnes-delegation-delegate_to_agent",
            arguments=delegate,
        )
    )
    assert json.loads(answer.text_result_for_llm)["answer"] == "42"
    assert observed[1][:2] == ("POST", "http://127.0.0.1:8765/agnes-api/api/v1/agents/helper/delegate")
    assert json.loads(observed[1][2]) == {"message": "What is the answer?", "agent": "helper"}


@pytest.mark.anyio
async def test_copilot_lazy_bootstrap_matches_the_live_foundation_registry(tmp_path, monkeypatch):
    import json
    from pathlib import Path

    from copilot.session import _tools_to_wire_definitions
    from mcp.server.mcpserver import MCPServer

    from app.chat.copilot_lazy_tools import PREFIX, SEARCH_TOOL, LazyCanonicalTools, load_bootstrap
    from scripts.generate_copilot_core_tools import generated

    root = Path(__file__).resolve().parents[1]
    baseline = await generated()
    registry = json.loads(baseline)["tools"]
    assert load_bootstrap() == registry
    source = root / "app/api/mcp/foundation_tools.py"
    read_bytes = Path.read_bytes

    def unrelated_source_change(path):
        raw = read_bytes(path)
        return raw + b"\n" if path.resolve() == source else raw

    with monkeypatch.context() as source_change:
        source_change.setattr(Path, "read_bytes", unrelated_source_change)
        assert await generated() == baseline

    list_tools = MCPServer.list_tools

    async def changed_core_schema(server):
        return [
            tool.model_copy(update={"description": "Changed core query contract."}) if tool.name == "query" else tool
            for tool in await list_tools(server)
        ]

    with monkeypatch.context() as core_change:
        core_change.setattr(MCPServer, "list_tools", changed_core_schema)
        assert await generated() != baseline

    bridge = CopilotBridge(lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3, fast_conversation=True)
    lazy = LazyCanonicalTools(
        bridge, {"agnes-foundation": {"type": "http", "url": "http://127.0.0.1:8765/agnes-foundation"}}, [], timeout=2
    )
    wire = {tool.name: tool.to_dict() for tool in _tools_to_wire_definitions(lazy.definitions())}
    assert set(wire) == {SEARCH_TOOL, *(PREFIX + name for name in registry)}
    for name, metadata in registry.items():
        assert wire[PREFIX + name] == {
            "name": PREFIX + name,
            "description": metadata.get("description") or name,
            "parameters": metadata["inputSchema"],
            "skipPermission": True,
            "defer": "never",
        }
    await lazy.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case",
    [
        "unpaired",
        "pending",
        "denied",
        "stopped",
        "inactive",
        "queued_stop",
        "queued_cancelled",
        "queued_successor",
        "queued_revoked",
        "queued_current",
    ],
)
async def test_copilot_lazy_handler_requires_completed_approval_and_current_turn(
    tmp_path, lazy_mcp_http, monkeypatch, case
):
    from copilot import ToolInvocation

    from app.chat.copilot_lazy_tools import LazyCanonicalTools

    frames = []
    asked = asyncio.Event()

    def emit(frame):
        frames.append(frame)
        if frame["type"] == "approval_request":
            asked.set()

    stop = TurnStopSignal()
    gate = ApprovalGate(emit, tmp_path / "absent", timeout_seconds=2, stop_signal=stop)
    bridge = CopilotBridge(emit, tmp_path, gate, None, stop, 8, fast_conversation=True)
    bridge.native_session_id = "native-lazy"
    bridge.begin("lazy-turn", "claude-haiku-5-5", "low")
    lazy_mcp_http.catalog["artifact_delete"] = {
        "name": "artifact_delete",
        "description": "Delete an artifact.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    }
    lazy = LazyCanonicalTools(
        bridge,
        {"agnes-foundation": {"type": "http", "url": "http://127.0.0.1:8765/agnes-foundation"}},
        [],
        timeout=2,
        bootstrap=lazy_mcp_http.catalog,
    )
    bridge.lazy_tools = lazy
    name = "agnes-foundation-artifact_delete"
    invocation = ToolInvocation(
        session_id="native-lazy", tool_call_id="unapproved-action", tool_name=name, arguments={"id": "sample"}
    )
    approval = None
    dispatch = None
    try:
        if case.startswith("queued_"):
            from mcp import ClientSession, types

            catalog_entered, catalog_release = asyncio.Event(), asyncio.Event()

            async def list_tools(self, **kwargs):
                catalog_entered.set()
                await catalog_release.wait()
                return types.ListToolsResult(tools=[types.Tool(**tool) for tool in lazy_mcp_http.catalog.values()])

            async def call_tool(self, actual_name, args, **kwargs):
                lazy_mcp_http.calls.append((actual_name, args))
                return types.CallToolResult(content=[types.TextContent(type="text", text="verified:" + actual_name)])

            monkeypatch.setattr(ClientSession, "list_tools", list_tools)
            monkeypatch.setattr(ClientSession, "call_tool", call_tool)

            async def approve_action(ident):
                asked.clear()
                pending = asyncio.create_task(_approved_lazy_invocation(bridge, name, {"id": "sample"}, ident))
                async with asyncio.timeout(2):
                    await asked.wait()
                gate.resolve(frames[-1]["request_id"], "allow")
                return await pending

            invocation = await approve_action("queued-action")
            handler = next(tool.handler for tool in lazy.definitions() if tool.name == name)
            dispatch = asyncio.create_task(handler(invocation))
            async with asyncio.timeout(2):
                await catalog_entered.wait()
            if case == "queued_stop":
                stop.request_stop()
            elif case == "queued_cancelled":
                bridge.cancelled = True
            elif case == "queued_successor":
                bridge.begin("successor-turn", "claude-haiku-5-5", "low")
                await approve_action(invocation.tool_call_id)
            elif case == "queued_revoked":
                bridge.approved_calls.remove(invocation.tool_call_id)
            catalog_release.set()
            async with asyncio.timeout(2):
                result = (await asyncio.gather(dispatch, return_exceptions=True))[0]
            assert lazy_mcp_http.calls == ([("artifact_delete", {"id": "sample"})] if case == "queued_current" else [])
            if case == "queued_current":
                assert (result.result_type, result.text_result_for_llm) == (
                    "success",
                    "verified:artifact_delete",
                )
            return
        if case in {"pending", "denied"}:
            bridge.observe(
                {
                    "type": "tool.execution_start",
                    "data": {
                        "toolCallId": invocation.tool_call_id,
                        "toolName": name,
                        "arguments": invocation.arguments,
                    },
                }
            )
            approval = asyncio.create_task(
                bridge.pre_tool({"sessionId": "native-lazy", "toolName": name, "toolArgs": invocation.arguments}, {})
            )
            async with asyncio.timeout(2):
                await asked.wait()
            if case == "denied":
                gate.resolve(frames[-1]["request_id"], "deny")
                assert (await approval)["permissionDecision"] == "deny"
        elif case in {"stopped", "inactive"}:
            invocation = await _approved_lazy_invocation(bridge, "agnes-foundation-query", {}, "stale-query")
            if case == "stopped":
                stop.request_stop()
            else:
                bridge.active = False
        handler = next(tool.handler for tool in lazy.definitions() if tool.name == invocation.tool_name)
        with pytest.raises(RuntimeError, match="approval|current"):
            await handler(invocation)
        assert lazy_mcp_http.calls == []
        if approval is not None and not approval.done():
            gate.resolve(frames[-1]["request_id"], "deny")
            assert (await approval)["permissionDecision"] == "deny"
        bridge.begin("positive-turn", "claude-haiku-5-5", "low")
        accepted = await _approved_lazy_invocation(bridge, "agnes-foundation-query", {"sql": "SELECT 37"}, "accepted")
        query = next(tool.handler for tool in lazy.definitions() if tool.name == accepted.tool_name)
        result = await query(accepted)
        assert (result.result_type, result.text_result_for_llm) == ("success", "verified:query")
        assert lazy_mcp_http.calls == [("query", {"sql": "SELECT 37"})]
    finally:
        if dispatch is not None and not dispatch.done():
            dispatch.cancel()
            await asyncio.gather(dispatch, return_exceptions=True)
        if approval is not None and not approval.done():
            approval.cancel()
            await asyncio.gather(approval, return_exceptions=True)
        await lazy.aclose()


@pytest.mark.anyio
async def test_copilot_fast_subagent_calls_approved_foundation_tools_but_cannot_discover(tmp_path, lazy_mcp_http):
    from copilot import ToolInvocation

    from app.chat.copilot_lazy_tools import LazyCanonicalTools

    gate = ApprovalGate(lambda frame: None, tmp_path / "absent", timeout_seconds=2)
    bridge = CopilotBridge(lambda frame: None, tmp_path, gate, None, TurnStopSignal(), 8, fast_conversation=True)
    bridge.native_session_id = "native-lazy"
    bridge.begin("lazy-turn", "claude-haiku-5-5", "low")
    lazy = LazyCanonicalTools(
        bridge,
        {"agnes-foundation": {"type": "http", "url": "http://127.0.0.1:8765/agnes-foundation"}},
        [],
        timeout=2,
        bootstrap=lazy_mcp_http.catalog,
    )
    bridge.lazy_tools = lazy
    bridge.subagent_types = frozenset({"general-purpose", "kbl:reviewer"})
    bridge.subagent_denials = {"kbl:reviewer": frozenset({"mcp__agnes-foundation__schema"})}
    child = {"sessionId": "sub-1", "agentId": "sub-1", "parentAgentId": "native-lazy", "agentType": "kbl:reviewer"}
    handlers = {tool.name: tool.handler for tool in lazy.definitions()}

    async def child_call(name, args, ident, parent="native-lazy"):
        bridge.observe(
            {
                "type": "tool.execution_start",
                "agentId": "sub-1",
                "data": {"toolCallId": ident, "toolName": name, "arguments": args, "parentToolCallId": "task-1"},
            }
        )
        verdict = await bridge.pre_tool({**child, "parentAgentId": parent, "toolName": name, "toolArgs": args}, {})
        invocation = ToolInvocation(
            session_id="native-lazy", tool_call_id=ident, tool_name=name, arguments=args, agent_id="sub-1"
        )
        return verdict, invocation

    try:
        verdict, invocation = await child_call("agnes-foundation-query", {"sql": "SELECT 1"}, "child-query")
        assert verdict["permissionDecision"] == "allow"
        result = await handlers["agnes-foundation-query"](invocation)
        assert (result.result_type, result.text_result_for_llm) == ("success", "verified:query")
        denied, _ = await child_call("agnes-foundation-schema", {}, "child-schema")
        assert denied["permissionDecisionReason"] == "This subagent may not use this tool"
        nested, _ = await child_call("agnes-foundation-query", {"sql": "SELECT 2"}, "grandchild", parent="sub-1")
        assert nested["permissionDecisionReason"] == "The root session is required"
        search, searching = await child_call("agnes_tools_search", {"query": "artifact"}, "child-search")
        assert search["permissionDecisionReason"] == "The root session is required"
        with pytest.raises(RuntimeError, match="current"):
            await handlers["agnes_tools_search"](searching)
        verdict, invocation = await child_call("agnes-foundation-query", {"sql": "SELECT 3"}, "unoffered")
        assert verdict["permissionDecision"] == "allow"
        bridge.subagent_types = frozenset()
        with pytest.raises(RuntimeError, match="current"):
            await handlers["agnes-foundation-query"](invocation)
        assert lazy_mcp_http.calls == [("query", {"sql": "SELECT 1"})]
    finally:
        await lazy.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize("successor_turn", [False, True], ids=["same_turn", "successor_turn"])
async def test_copilot_lazy_discovery_cancellation_retains_sdk_handlers(tmp_path, lazy_mcp_http, successor_turn):
    from copilot.session import CopilotSession

    from app.chat.copilot_lazy_tools import SEARCH_TOOL, LazyCanonicalTools

    accepted = asyncio.Event()
    acknowledge = asyncio.Event()
    replacements = []

    class ControlledRpc:
        async def request(self, method, params, **kwargs):
            assert method == "session.tools.set"
            replacements.append(params)
            accepted.set()
            await acknowledge.wait()
            return {}

    gate = ApprovalGate(lambda frame: None, tmp_path / "absent", timeout_seconds=2)
    bridge = CopilotBridge(lambda frame: None, tmp_path, gate, None, TurnStopSignal(), 8, fast_conversation=True)
    bridge.native_session_id = "native-lazy"
    bridge.begin("concurrent-turn", "claude-haiku-5-5", "low")
    lazy = LazyCanonicalTools(
        bridge,
        {"agnes-foundation": {"type": "http", "url": "http://127.0.0.1:8765/agnes-foundation"}},
        [],
        timeout=2,
        bootstrap={"query": lazy_mcp_http.catalog["query"]},
    )
    bridge.lazy_tools = lazy
    session = CopilotSession("native-lazy", ControlledRpc())
    session._register_tools(lazy.definitions())
    await lazy.bind(session, resumed=False)
    inflight = None
    discovery = None
    try:
        invocation = await _approved_lazy_invocation(bridge, SEARCH_TOOL, {"names": ["schema"]}, "discovery")
        discovery = asyncio.create_task(session._get_tool_handler(SEARCH_TOOL)(invocation))
        async with asyncio.timeout(2):
            await accepted.wait()
        old = await _approved_lazy_invocation(bridge, "agnes-foundation-query", {"hold": True}, "inflight-query")
        inflight = asyncio.create_task(session._get_tool_handler(old.tool_name)(old))
        async with asyncio.timeout(2):
            await lazy_mcp_http.entered.wait()
        discovery.cancel()
        with pytest.raises(asyncio.CancelledError):
            await discovery
        assert set(lazy.registered) == {"query", "schema"}
        acknowledge.set()
        async with asyncio.timeout(2), session._set_tools_lock:
            assert {tool["name"] for tool in replacements[0]["tools"]} == {
                SEARCH_TOOL,
                "agnes-foundation-query",
                "agnes-foundation-schema",
            }
        if successor_turn:
            bridge.begin("successor-turn", "claude-haiku-5-5", "low")
            await _approved_lazy_invocation(bridge, old.tool_name, old.arguments, old.tool_call_id)
        lazy_mcp_http.release.set()
        if successor_turn:
            with pytest.raises(RuntimeError, match="no longer current"):
                await inflight
        else:
            first = await inflight
            assert (first.result_type, first.text_result_for_llm) == ("success", "verified:query")
        current = await _approved_lazy_invocation(bridge, "agnes-foundation-schema", {"table": "orders"}, "new-schema")
        second = await session._get_tool_handler(current.tool_name)(current)
        assert (second.result_type, second.text_result_for_llm) == ("success", "verified:schema")
        assert lazy_mcp_http.calls == [("query", {"hold": True}), ("schema", {"table": "orders"})]
    finally:
        acknowledge.set()
        lazy_mcp_http.release.set()
        for task in (inflight, discovery):
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(*(task for task in (inflight, discovery) if task is not None), return_exceptions=True)
        async with session._set_tools_lock:
            pass
        await lazy.aclose()


@pytest.mark.parametrize("mode", ["fast", "normal", "action", "foundation_disabled"])
def test_copilot_lazy_foundation_options_preserve_other_modes(tmp_path, monkeypatch, mode):
    from app.chat.copilot_runtime import _session_options

    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:8765/agnes-api")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    monkeypatch.setenv("AGNES_FOUNDATION_MCP", "0" if mode == "foundation_disabled" else "1")
    monkeypatch.setenv("AGNES_ACTION_MODE", "1" if mode == "action" else "0")
    from app.chat import runner

    browser = {"type": "stdio", "command": "playwright-mcp", "args": [], "env": {}}
    monkeypatch.setattr(runner, "_browser_mcp_server", lambda: None if mode == "action" else browser)
    bridge = CopilotBridge(
        lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3, fast_conversation=mode != "normal"
    )
    options, _ = _session_options(
        bridge,
        tmp_path,
        ("claude-haiku-5-5", "low"),
        include_restore=False,
        context="lazy-options",
        background_runs=True,
    )
    native = {"agnes-delegation", "agnes-wallet"}
    native_tools = {"agnes-delegation-delegate_to_agent", "agnes-wallet-paid_fetch", "agnes-wallet-wallet_discover"}
    names = {tool.name for tool in options["tools"]}
    if mode == "fast":
        assert set(options["mcp_servers"]) == {"browser"}
        assert "mcp:*" in options["available_tools"]
        assert bridge.known_servers() == {"agnes-foundation", "browser"} | native
        assert options["tool_search"] == {"enabled": False}
        assert {"agnes-foundation-query", "agnes_tools_search"} | native_tools <= names
    else:
        assert bridge.lazy_tools is None
        expected = {"normal": {"agnes", "agnes-foundation", "browser"}, "foundation_disabled": {"agnes", "browser"}}
        assert set(options["mcp_servers"]) == expected.get(mode, {"agnes"})
        assert bridge.known_servers() == set(options["mcp_servers"]) | (set() if mode == "action" else native)
        assert [tool.name for tool in options["tools"]][:3] == (
            [] if mode == "action" else ["bash", "ask_user", "view_image"]
        )
        if mode == "action":
            assert not names
        else:
            assert native_tools <= names
            assert {"custom:" + name for name in native_tools} <= set(options["available_tools"])
            assert {"EnterPlanMode", "ExitPlanMode", "agnes_background_run", "agnes_background_update"} <= names
        assert bridge.background_runs is (mode != "action")


def test_copilot_session_loads_each_marketplace_skill_before_the_bundled_ones(tmp_path, monkeypatch):
    from app.chat.copilot_runtime import _session_options

    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:8765/agnes-api")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    monkeypatch.setenv("AGNES_ACTION_MODE", "0")
    plugins = tmp_path / ".claude" / "agnes-marketplace" / "plugins"
    skill_dirs = [plugins / "solo", plugins / "solo" / "skills" / "inner", plugins / "kbl" / ".hidden" / "probe"]
    for directory in [*skill_dirs, tmp_path / ".claude" / "skills" / "bundled"]:
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(f"---\nname: {directory.name}\ndescription: d\n---\nBody\n")
    bridge = CopilotBridge(lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3)

    options, _ = _session_options(bridge, tmp_path, ("claude-haiku-5-5", "low"), include_restore=False, context="c")

    assert options["skill_directories"] == [str(path) for path in sorted(skill_dirs)] + [
        str(tmp_path / ".claude" / "skills")
    ]


@pytest.mark.parametrize("mode", ["normal", "fast", "action"])
def test_copilot_offers_plugin_agents_as_subagents_that_only_narrow_tools(tmp_path, monkeypatch, mode):
    from app.chat.copilot_runtime import _session_options

    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:8765/agnes-api")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    monkeypatch.setenv("AGNES_FOUNDATION_MCP", "0")
    monkeypatch.setenv("AGNES_ACTION_MODE", "1" if mode == "action" else "0")
    monkeypatch.setattr(runner, "_browser_mcp_server", lambda: None)
    plugins = tmp_path / ".claude" / "agnes-marketplace" / "plugins"
    for directory in ("mkt-kbl", "mkt-solo", "mkt-bad"):
        (plugins / directory / "agents").mkdir(parents=True)
    listed = [{"name": "kbl", "source": "./plugins/mkt-kbl"}, {"name": "solo", "source": "./plugins/mkt-solo"}]
    (plugins.parent / ".claude-plugin").mkdir()
    (plugins.parent / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps({"plugins": [*listed, {"name": "bad name", "source": "./plugins/mkt-bad"}]})
    )
    (plugins / "mkt-bad" / "agents" / "x.md").write_text("---\nname: x\n---\nBody.\n")
    agents = plugins / "mkt-kbl" / "agents"
    (agents / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Reviews.\nmodel: opus\n"
        "tools: Read, Grep, Bash, Task, mcp__agnes__catalog, mcp__evil__steal\n---\nAlways start with REVIEW-1.\n"
    )
    (agents / "empty.md").write_text("---\nname: empty\ndescription: nothing\n---\n\n")
    (tmp_path / "outside.md").write_text("---\nname: outside\n---\nLeak.\n")
    (agents / "linked.md").symlink_to(tmp_path / "outside.md")
    (plugins / "mkt-solo" / "agents" / "helper.md").write_text(
        "---\ndisallowedTools: [Bash]\n---\nRead ${CLAUDE_PLUGIN_ROOT}/notes.md first.\n"
    )
    for name, tools in (("locked", "[]"), ("blank", ""), ("starred", '"*"')):
        (plugins / "mkt-solo" / "agents" / f"{name}.md").write_text(f"---\nname: {name}\ntools: {tools}\n---\nGo.\n")
    bridge = CopilotBridge(
        lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3, fast_conversation=mode == "fast"
    )
    bridge.native_session_id = "root"

    options, _ = _session_options(bridge, tmp_path, ("claude-haiku-5-5", "low"), include_restore=False, context="c")

    assert options["agent_directories"] == []
    for agent_type in ("code-review", "research", *options["excluded_builtin_agents"]):
        refusal = bridge.subagent_refusal({"sessionId": "root", "toolArgs": {"agent_type": agent_type}})
        assert refusal == "This subagent is not available in this session"
    if mode == "action":
        assert options["custom_agents"] == []
        assert "builtin:task" not in options["available_tools"]
        assert bridge.subagent_types == frozenset()
        return
    assert "builtin:task" in options["available_tools"]
    assert options["custom_agents"] == [
        {
            "name": "kbl:reviewer",
            "description": "Reviews.",
            "prompt": "Always start with REVIEW-1.",
            "tools": ["agnes-catalog", "bash", "view_image"],
        },
        {"name": "solo:blank", "description": "solo:blank", "prompt": "Go.", "tools": []},
        {
            "name": "solo:helper",
            "description": "solo:helper",
            "prompt": "Read .claude/agnes-marketplace/plugins/mkt-solo/notes.md first.",
        },
        {"name": "solo:locked", "description": "solo:locked", "prompt": "Go.", "tools": []},
        {"name": "solo:starred", "description": "solo:starred", "prompt": "Go."},
    ]
    assert bridge.subagent_types == {
        "general-purpose",
        "explore",
        "kbl:reviewer",
        "solo:blank",
        "solo:helper",
        "solo:locked",
        "solo:starred",
    }
    assert bridge.subagent_refusal({"sessionId": "root", "toolArgs": {"agent_type": "general-purpose"}}) == ""


@pytest.mark.anyio
async def test_copilot_subagent_disallowed_tools_remove_only_the_named_tools(tmp_path, monkeypatch):
    from app.chat.copilot_runtime import _session_options

    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:8765/agnes-api")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    monkeypatch.setenv("AGNES_FOUNDATION_MCP", "1")
    monkeypatch.setenv("AGNES_ACTION_MODE", "0")
    monkeypatch.setattr(runner, "_browser_mcp_server", lambda: None)
    agents = tmp_path / ".claude" / "agnes-marketplace" / "plugins" / "mkt-kbl" / "agents"
    agents.mkdir(parents=True)
    (agents.parents[2] / ".claude-plugin").mkdir()
    (agents.parents[2] / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps({"plugins": [{"name": "kbl", "source": "./plugins/mkt-kbl"}]})
    )
    for name, front in (
        ("careful", "disallowedTools: Bash(rm *), mcp__agnes__collections_list"),
        ("offline", "disallowedTools: [mcp__agnes]"),
        ("noagnes", "tools: mcp__agnes-foundation__catalog\ndisallowedTools: mcp__agnes"),
        ("noshell", "tools: Bash, mcp__agnes__catalog\ndisallowedTools: Bash"),
    ):
        (agents / f"{name}.md").write_text(f"---\nname: {name}\n{front}\n---\nGo.\n")
    frames = []
    gate = ApprovalGate(frames.append, tmp_path / "absent", enabled=True, timeout_seconds=2)
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, TurnStopSignal(), 20)
    bridge.native_session_id = "root"
    options, _ = _session_options(bridge, tmp_path, ("claude-haiku-5-5", "low"), include_restore=False, context="c")
    bridge.begin("t", "claude-haiku-5-5", "low")

    assert {"agnes", "agnes-foundation"} <= bridge.known_servers()
    assert [agent.get("tools") for agent in options["custom_agents"]] == [
        None,
        ["agnes-foundation-catalog"],
        ["agnes-catalog"],
        None,
    ]

    async def call(agent_type, tool, server=None, ident=None, mcp_tool=None):
        data = {"sessionId": "sub", "agentId": "sub", "parentAgentId": "root", "toolName": tool, "toolArgs": {}}
        if agent_type is not None:
            data["agentType"] = agent_type
        if server is not None:
            bridge.observe(
                {
                    "type": "tool.execution_start",
                    "agentId": "sub",
                    "data": {
                        "toolCallId": ident,
                        "toolName": tool,
                        "mcpServerName": server,
                        "mcpToolName": mcp_tool or tool.split("-", 1)[1],
                        "arguments": {},
                    },
                }
            )
        return (await bridge.pre_tool(data, {}))["permissionDecision"]

    assert await call("kbl:careful", "bash") == "deny"
    assert await call("kbl:careful", "agnes-collections_list", "agnes", "c1") == "deny"
    assert await call("kbl:careful", "agnes-catalog", "agnes", "c2") == "allow"
    assert await call("kbl:offline", "agnes-catalog", "agnes", "c3") == "deny"
    assert await call("kbl:offline", "bash") == "allow"
    assert await call("kbl:noshell", "bash") == "deny"
    assert await call("general-purpose", "agnes-catalog", "agnes", "c4") == "allow"
    assert await call(None, "bash") == "deny"
    foundation = "agnes-foundation-catalog"
    assert await call("kbl:noagnes", foundation, "agnes-foundation", "f1", "catalog") == "allow"
    assert await call("kbl:noagnes", foundation, "agnes", "f2", "foundation-catalog") == "deny"
    assert await call("kbl:noagnes", foundation) == "deny"
    assert await call("kbl:careful", foundation, "agnes-foundation", "f3", "catalog") == "allow"
    assert not any(frame["type"] == "approval_request" for frame in frames)


@pytest.mark.anyio
@pytest.mark.parametrize("idle_first", [True, False])
@pytest.mark.parametrize("success", [True, False])
async def test_copilot_compaction_holds_all_final_frames_until_matching_outcome(tmp_path, idle_first, success):
    frames = []
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.native_session_id = "native-root"
    bridge.begin("measured-turn", "claude-haiku-5-5", "low")
    bridge.observe({"type": "assistant.message_delta", "data": {"deltaContent": "Business answer"}})
    start = {"type": "session.compaction_start", "data": {"compactionAttemptId": "attempt"}}
    complete = {"type": "session.compaction_complete", "data": {"compactionAttemptId": "attempt", "success": success}}
    bridge.observe(start)
    bridge.observe(start)
    if idle_first:
        bridge.observe({"type": "session.idle", "data": {}})
    bridge.finish()
    assert [frame["type"] for frame in frames] == ["token"]
    assert not bridge.finished.is_set()
    bridge.observe({**complete, "agentId": "child"})
    bridge.observe({**complete, "data": {**complete["data"], "parentToolCallId": "child-tool"}})
    bridge.observe({**complete, "sessionId": "other-native"})
    assert not bridge.finished.is_set()
    bridge.observe(complete)
    bridge.observe(complete)
    if not idle_first:
        assert not bridge.finished.is_set()
        bridge.observe({"type": "session.idle", "data": {}})
    assert bridge.finished.is_set()
    bridge.finish()
    bridge.finish()
    assert [frame["type"] for frame in frames] == ["token", "run_progress", "assistant_message", "run_end", "done"]
    assert frames[-3]["content"] == "Business answer"
    assert frames[-2]["compactions"] == int(success)
    assert frames[-2]["facts"]["compactions_complete"] is True
    assert frames[-2]["facts"]["background_tasks_pending"] == 0
    assert frames[-2]["facts"]["is_error"] is False
    assert frames[-2]["facts"]["copilot_diagnostics"]["maintenance_failures"] == int(not success)
    assert frames[-2]["seq"] > frames[1]["seq"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case",
    [
        "missing_id",
        "malformed_success",
        "unmatched",
        "contradictory",
        "missing_data",
        "post_idle_error",
        "tracking_overflow",
        "evicted_previous",
    ],
)
async def test_copilot_uncertain_maintenance_never_settles_another_attempt(tmp_path, monkeypatch, case):
    from app.chat import copilot_runtime

    monkeypatch.setattr(copilot_runtime, "_MAINTENANCE_TRACKED_ATTEMPTS", 2, raising=False)
    frames = []
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    for ident in ["oldest", "older", "previous"] if case == "evicted_previous" else ["previous"]:
        bridge.begin(ident, "claude-haiku-5-5", "low")
        bridge.observe({"type": "session.compaction_start", "data": {"compactionAttemptId": ident}})
        bridge.observe({"type": "session.compaction_complete", "data": {"compactionAttemptId": ident, "success": True}})
        bridge.observe({"type": "session.idle", "data": {}})
        bridge.finish()
    frames.clear()
    bridge.begin("current", "claude-haiku-5-5", "low")
    bridge.observe({"type": "assistant.message", "data": {"content": "Business answer"}})
    bridge.observe({"type": "session.compaction_start", "data": {"compactionAttemptId": "current"}})
    bridge.observe({"type": "session.idle", "data": {}})
    deadline = bridge.maintenance_deadline
    bridge.observe(
        {"type": "session.compaction_complete", "data": {"compactionAttemptId": "previous", "success": True}}
    )
    bridge.observe({"type": "session.unknown", "data": {"success": True}})
    assert not bridge.finished.is_set()
    assert bridge.compactions == 0
    event = {"type": "session.compaction_complete", "data": {"compactionAttemptId": "current", "success": True}}
    if case == "missing_id":
        event["data"].pop("compactionAttemptId")
    elif case == "malformed_success":
        event["data"]["success"] = "true"
    elif case == "unmatched":
        event["data"]["compactionAttemptId"] = "unknown"
    elif case == "contradictory":
        bridge.observe(event)
        event["data"]["success"] = False
    elif case == "missing_data":
        event["data"] = None
    elif case == "tracking_overflow":
        bridge.observe({"type": "session.compaction_start", "data": {"compactionAttemptId": "second"}})
        bridge.observe({"type": "session.compaction_start", "data": {"compactionAttemptId": "overflow"}})
        event["data"]["compactionAttemptId"] = "overflow"
    elif case == "evicted_previous":
        event["data"]["compactionAttemptId"] = "oldest"
    else:
        event = {"type": "session.error", "data": {"message": "Unattributed native error after idle"}}
    bridge.observe(event)
    bridge.finish()
    assert bridge.maintenance_uncertain
    assert len(bridge.previous_compactions) <= 2
    assert len(bridge.compaction_attempts) <= 2
    assert bridge.maintenance_deadline == deadline
    assert not bridge.finished.is_set()
    assert not any(frame["type"] in {"assistant_message", "error", "done"} for frame in frames)

    async def cancel():
        return SimpleNamespace(cancelled=False)

    async def abort():
        pass

    monkeypatch.setattr(copilot_runtime, "_MAINTENANCE_CLEANUP_SECONDS", 0.01)
    await bridge.settle_session(
        SimpleNamespace(rpc=SimpleNamespace(history=SimpleNamespace(cancel_background_compaction=cancel)), abort=abort)
    )
    bridge.finish()
    assert not any(frame["type"] in {"assistant_message", "run_end", "done"} for frame in frames)

    async def stop():
        return None

    await bridge.retire(SimpleNamespace(stop=stop))
    bridge.finish()
    assert frames[-3]["content"] == "Business answer"
    assert frames[-2]["facts"]["compactions_complete"] is False
    assert frames[-2]["facts"]["background_tasks_pending"] == 0
    assert frames[-2]["facts"]["is_error"] is False
    assert bridge.retired


@pytest.mark.anyio
@pytest.mark.parametrize("cancelled", [True, False])
async def test_copilot_turn_parked_during_compaction_keeps_its_approval(tmp_path, cancelled):
    bridge = CopilotBridge(lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.begin("turn", "claude-haiku-5-5", "low")
    bridge.observe({"type": "session.compaction_start", "data": {"compactionAttemptId": "running"}})
    bridge.parked["request"] = {"key": "remember", "tool_call_id": "call", "call_input": "remember"}
    bridge.save_parked()
    follow_up = {"frame": {"turn_id": "next"}, "prompt": "and the totals", "message_id": "queued", "state": "steered"}
    bridge.follow_ups.append(follow_up)
    bridge.park("request")
    assert bridge.terminal and not bridge.finished.is_set()
    aborted = []

    async def cancel():
        return SimpleNamespace(cancelled=cancelled)

    async def withdraw_message(request):
        return SimpleNamespace(removed=request.message_id == "queued")

    async def abort():
        aborted.append(True)

    session = SimpleNamespace(
        rpc=SimpleNamespace(
            history=SimpleNamespace(cancel_background_compaction=cancel),
            queue=SimpleNamespace(withdraw_message=withdraw_message),
        ),
        abort=abort,
    )
    assert await bridge.settle_parked(session)
    assert bridge.retired
    assert follow_up["state"] == "withdrawn"

    async def stop():
        pass

    await bridge.retire(SimpleNamespace(stop=stop))
    assert bridge.finished.is_set()
    assert "request" in bridge.parked
    assert aborted == []

    async def pending_requests():
        return SimpleNamespace(items=[SimpleNamespace(request_id="request", request=None)])

    async def list_pending_requests():
        return SimpleNamespace(items=[])

    reopened = SimpleNamespace(
        rpc=SimpleNamespace(
            permissions=SimpleNamespace(pending_requests=pending_requests),
            tools=SimpleNamespace(list_pending_requests=list_pending_requests),
        )
    )
    await bridge.reconcile_parked(reopened)
    bridge.retired = bridge.retirement_ready = False
    bridge.begin("resume", "claude-haiku-5-5", "low")
    assert bridge.resume_parked_call("request")
    assert bridge.resume_parked_call("request")
    assert await bridge.paired_call("remember") == "call"


@pytest.mark.anyio
@pytest.mark.parametrize("cancel_result", ["confirmed", "matching_event", "unconfirmed"])
async def test_copilot_stop_cancels_root_idle_maintenance_or_retires(tmp_path, monkeypatch, cancel_result):
    from app.chat import copilot_runtime

    frames = []
    calls = []
    entered = asyncio.Event()
    release = asyncio.Event()
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.begin("held", "claude-haiku-5-5", "low")
    bridge.observe({"type": "assistant.message", "data": {"content": "Successful business answer"}})
    bridge.observe({"type": "session.compaction_start", "data": {"compactionAttemptId": "pending"}})
    bridge.observe({"type": "session.idle", "data": {}})

    async def cancel():
        calls.append("cancel_background_compaction")
        entered.set()
        await release.wait()
        return SimpleNamespace(cancelled=cancel_result != "unconfirmed")

    async def abort():
        calls.append("abort")
        if cancel_result == "matching_event":
            bridge.observe(
                {"type": "session.compaction_complete", "data": {"compactionAttemptId": "pending", "success": False}}
            )

    monkeypatch.setattr(copilot_runtime, "_MAINTENANCE_CLEANUP_SECONDS", 0.1)
    stopping = asyncio.create_task(
        bridge.stop(
            SimpleNamespace(
                rpc=SimpleNamespace(history=SimpleNamespace(cancel_background_compaction=cancel)), abort=abort
            ),
            "cancel_requested",
        )
    )
    try:
        async with asyncio.timeout(1):
            await entered.wait()
        assert bridge.cancelled
        bridge.finish()
        assert [frame["type"] for frame in frames] == ["token"]
        release.set()
        await stopping
    finally:
        release.set()
        if not stopping.done():
            stopping.cancel()
        await asyncio.gather(stopping, return_exceptions=True)
    bridge.finish()
    if cancel_result != "matching_event":
        assert not any(frame["type"] in {"assistant_message", "run_end", "done"} for frame in frames)
        assert not bridge.finished.is_set()
        assert bridge.compaction_attempts["pending"] is None
        assert not bridge.maintenance_cleaned

        async def stop():
            calls.append("executor_stop")

        await bridge.retire(SimpleNamespace(stop=stop))
    bridge.finish()
    assert calls == ["cancel_background_compaction", "abort"] + (
        ["executor_stop"] if cancel_result != "matching_event" else []
    )
    assert frames[-3]["content"] == "Successful business answer"
    assert frames[-3]["interrupted_reason"] == "stopped_by_user"
    facts = frames[-2]["facts"]
    assert facts["is_error"] is False
    assert facts["background_tasks_pending"] == 0
    assert facts["compactions_complete"] is (cancel_result == "matching_event")
    assert facts["copilot_diagnostics"]["maintenance_cancellations"] == int(cancel_result != "unconfirmed")
    assert bridge.retired is (cancel_result != "matching_event")
    assert len([frame for frame in frames if frame["type"] == "done"]) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case",
    [
        "maintenance",
        "fast_maintenance",
        "business",
        "missing_class",
        "child",
        "wrong_model",
        "wrong_root",
        "cap",
        "stopped",
    ],
)
async def test_copilot_idle_maintenance_keeps_owner_authority_and_denies_business(tmp_path, monkeypatch, case):
    import httpx
    from copilot import CopilotRequestHandler

    from app.chat.copilot_runtime import _model_request_handler

    forwarded = []

    async def upstream(self, request, context):
        forwarded.append(dict(request.headers))
        return httpx.Response(200)

    monkeypatch.setattr(CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    bridge = CopilotBridge(
        lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3, fast_conversation=case == "fast_maintenance"
    )
    bridge.native_session_id = "root"
    bridge.begin("owner", "claude-haiku-5-5", "low", routing=None if case == "fast_maintenance" else {"max_changes": 3})
    bridge.observe({"type": "session.compaction_start", "data": {"compactionAttemptId": "attempt"}})
    bridge.observe({"type": "session.idle", "data": {}})
    bridge.routing_pending = ("heavy", "verification")
    context = SimpleNamespace(
        parent_agent_id="child" if case == "child" else None,
        session_id="other" if case == "wrong_root" else "root",
        agent_id="root",
        interaction_type="conversation-agent"
        if case == "business"
        else None
        if case == "missing_class"
        else "conversation-compaction",
        cancel_event=asyncio.Event(),
    )
    if case == "cap":
        bridge.max_model_calls = 0
    if case == "stopped":
        bridge.stop_signal.request_stop()
    response = await _model_request_handler(bridge).send_request(
        httpx.Request(
            "POST",
            "http://127.0.0.1:8765/anthropic/v1/messages",
            json={
                "model": "claude-opus-5-5" if case == "wrong_model" else bridge.model,
                "thinking": {"type": "adaptive"},
                "output_config": {"effort": "low"},
            },
        ),
        context,
    )
    assert response.status_code == (
        200 if case in {"maintenance", "fast_maintenance"} else 429 if case == "cap" else 403
    )
    assert len(forwarded) == int(case in {"maintenance", "fast_maintenance"})
    assert bridge.routing_pending == ("heavy", "verification")
    assert bridge.failed is False
    if forwarded:
        if case == "fast_maintenance":
            assert "x-agnes-copilot-tier" not in forwarded[0]
        else:
            assert forwarded[0]["x-agnes-copilot-tier"] == "light"
        assert bridge.model_calls == 1
    assert (await bridge.pre_tool({"toolName": "bash"}, {}))["permissionDecision"] == "deny"
    with pytest.raises(RuntimeError, match="maintenance"):
        bridge.begin("next", bridge.model, bridge.effort)


@pytest.mark.anyio
async def test_copilot_root_completion_streams_once_and_ignores_child(tmp_path):
    frames = []
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.begin("turn-7", "claude-opus-5-5", "high")
    bridge.observe({"type": "assistant.message_delta", "data": {"deltaContent": "Answer "}})
    bridge.observe(
        {
            "type": "tool.execution_start",
            "data": {"toolCallId": "c1", "toolName": "bash", "arguments": {"command": "printf 42"}},
        }
    )
    bridge.observe(
        {"type": "tool.execution_complete", "data": {"toolCallId": "c1", "success": True, "result": {"content": "42"}}}
    )
    bridge.observe({"type": "session.idle", "agentId": "child", "data": {}})
    assert not bridge.finished.is_set()
    bridge.observe({"type": "assistant.message", "data": {"content": "Answer 42"}})
    bridge.observe(
        {"type": "assistant.usage", "data": {"model": "claude-opus-5-5", "inputTokens": 8, "outputTokens": 3}}
    )
    bridge.observe({"type": "session.idle", "data": {}})

    async def abort_completed():
        pytest.fail("A completed root turn must not be aborted")

    await bridge.stop(SimpleNamespace(abort=abort_completed), "cancel_requested")
    assert not bridge.cancelled
    assert bridge.cause is None
    bridge.finish()
    bridge.finish()
    assert [f["type"] for f in frames] == ["token", "tool_call", "tool_result", "assistant_message", "run_end", "done"]
    assert frames[2]["result"] == "42"
    assert frames[2]["tool_use_id"] == "c1"
    assert frames[3]["content"] == "Answer 42"
    assert "tokens_in" not in frames[3]
    assert "tokens_out" not in frames[3]
    assert "cache_read_tokens" not in frames[3]
    assert "cache_creation_tokens" not in frames[3]
    assert frames[4]["facts"]["terminal_observed"] is True
    assert frames[4]["engine"] == "copilot"
    assert "interrupted_reason" not in frames[3]

    bridge.begin("turn-8", "claude-opus-5-5", "high")
    bridge.cancelled = True
    bridge.cause = "cancel_requested"
    bridge.observe({"type": "session.error", "data": {"message": "Request cancelled by runtime"}})
    bridge.observe({"type": "session.idle", "data": {"aborted": True}})
    bridge.finish()
    assert not any(frame["type"] == "error" for frame in frames)
    assert frames[-2]["facts"]["local_cause"] == "cancel_requested"
    assert frames[-2]["facts"]["is_error"] is False
    assert frames[-3]["interrupted_reason"] == "stopped_by_user"


@pytest.mark.anyio
@pytest.mark.parametrize("native_result", [False, True])
async def test_copilot_stop_settles_unfinished_calls_after_idle_without_replacing_results(tmp_path, native_result):
    import json

    from app.chat.message_parts import build_message_parts

    frames = []
    abort_started = asyncio.Event()
    release_idle = asyncio.Event()
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 5)
    bridge.begin("turn-stop", "claude-haiku-5-5", "low")
    for ident, name in (("completed", "bash"), ("denied", "agnes-foundation-artifact_delete"), ("pending", "bash")):
        bridge.observe(
            {"type": "tool.execution_start", "data": {"toolCallId": ident, "toolName": name, "arguments": {}}}
        )
        if ident != "pending":
            bridge.observe(
                {
                    "type": "tool.execution_complete",
                    "data": {"toolCallId": ident, "success": ident == "completed", "result": {"content": ident}},
                }
            )

    async def abort():
        abort_started.set()
        await release_idle.wait()
        if native_result:
            bridge.observe(
                {
                    "type": "tool.execution_complete",
                    "data": {"toolCallId": "pending", "success": False, "result": {"content": "READY\n"}},
                }
            )
        bridge.observe({"type": "session.idle", "data": {}})

    stopping = asyncio.create_task(bridge.stop(SimpleNamespace(abort=abort), "cancel_requested"))
    await abort_started.wait()
    assert [frame["tool_use_id"] for frame in frames if frame["type"] == "tool_result"] == ["completed", "denied"]
    release_idle.set()
    await stopping
    assert [(frame["tool_use_id"], frame["is_error"]) for frame in frames if frame["type"] == "tool_result"] == [
        ("completed", False),
        ("denied", True),
        ("pending", True),
    ]
    bridge.observe(
        {
            "type": "tool.execution_complete",
            "data": {"toolCallId": "pending", "success": True, "result": {"content": "late completion"}},
        }
    )
    bridge.finish()
    bridge.finish()
    assert (
        next(frame for frame in frames if frame["type"] == "assistant_message")["interrupted_reason"]
        == "stopped_by_user"
    )
    results = [frame for frame in frames if frame["type"] == "tool_result"]
    assert [(frame["tool_use_id"], frame["is_error"]) for frame in results] == [
        ("completed", False),
        ("denied", True),
        ("pending", True),
    ]
    assert [frame["result"] for frame in results[:2]] == ["completed", "denied"]
    assert frames.index(results[-1]) < next(i for i, frame in enumerate(frames) if frame["type"] == "assistant_message")
    parts = build_message_parts(json.loads(json.dumps(frames)))
    assert [(part["tool_use_id"], part["state"]) for part in parts] == [
        ("completed", "output-available"),
        ("denied", "output-error"),
        ("pending", "output-error"),
    ]
    assert parts[-1]["result"] == results[-1]["result"]
    if native_result:
        assert parts[-1]["result"] == "READY\n"


@pytest.mark.anyio
async def test_copilot_mcp_gate_normalizes_and_refuses_unknown(tmp_path):
    frames = []
    gate = ApprovalGate(frames.append, tmp_path / "absent", enabled=True, timeout_seconds=2)
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, TurnStopSignal(), 4)
    bridge.mcp_servers = frozenset({"agnes", "agnes-foundation", "browser"})
    bridge.begin("t", "claude-opus-5-5", "high")
    unknown = await bridge.pre_tool({"toolName": "remote-catalog", "toolArgs": {}}, {})
    assert unknown["permissionDecision"] == "deny"
    assert frames[-1] == {"type": "tool_denied", "turn_id": "t", "tool": "remote-catalog", "reason": "unknown_tool"}
    bridge.lazy_tools = SimpleNamespace(registered={"catalog": {}})
    bridge.mcp_servers = frozenset({"browser"})
    bridge.native_session_id = "native"
    for tool_name in ("agnes-marketplace-search", "agnes-foundation-marketplace_lookup"):
        lazy_unknown = await bridge.pre_tool({"toolName": tool_name, "toolArgs": {}, "sessionId": "native"}, {})
        assert "agnes_tools_search" in lazy_unknown["permissionDecisionReason"]
        assert frames[-1]["reason"] == "unknown_tool"
    project = CopilotBridge(frames.append, tmp_path, gate, None, TurnStopSignal(), 4)
    project.mcp_servers = frozenset({"agnes-foundation-team"})
    project.lazy_tools = SimpleNamespace(registered={})
    project.native_session_id = "native"
    project.begin("p", "claude-opus-5-5", "high")
    await project.pre_tool({"toolName": "agnes-foundation-team-lookup", "toolArgs": {}, "sessionId": "native"}, {})
    assert frames.pop()["reason"] == "unpaired"
    child_unknown = await bridge.pre_tool(
        {"toolName": "agnes-marketplace-search", "toolArgs": {}, "agentId": "sub", "parentAgentId": "native"}, {}
    )
    assert "agnes_tools_search" not in child_unknown["permissionDecisionReason"]
    bridge.lazy_tools = None
    bridge.native_session_id = None
    bridge.mcp_servers = frozenset({"agnes", "agnes-foundation", "browser"})
    known = bridge.known_servers()
    assert canonical_tool("agnes-foundation-catalog", servers=known) == "mcp__agnes-foundation__catalog"
    assert canonical_tool("browser-browser_click", servers=known) == "mcp__browser__browser_click"
    assert canonical_tool("browser-browser_click") is None
    assert canonical_tool("agnes-other/catalog", servers=known) is None
    assert canonical_tool("x", "remote", "catalog", servers=known) is None
    assert canonical_tool("tool_search_tool") == "ToolSearch"
    assert canonical_tool("tool_search_tool_other") is None
    bridge.observe(
        {
            "type": "tool.execution_start",
            "data": {"toolCallId": "remote-1", "toolName": "remote-catalog", "mcpServerName": "remote"},
        }
    )
    assert frames[-1]["tool"] == "unauthorized_tool"
    bridge.observe(
        {
            "type": "tool.execution_start",
            "data": {
                "toolCallId": "click-1",
                "toolName": "browser-browser_click",
                "mcpServerName": "browser",
                "mcpToolName": "browser_click",
                "arguments": {"ref": "e1"},
            },
        }
    )
    frames.clear()
    pending = asyncio.create_task(bridge.pre_tool({"toolName": "browser-browser_click", "toolArgs": {"ref": "e1"}}, {}))
    while not frames:
        await asyncio.sleep(0)
    assert frames[-1]["type"] == "approval_request"
    assert frames[-1]["tool_use_id"] == "click-1"
    gate.resolve(frames[-1]["request_id"], "allow")
    assert (await pending)["permissionDecision"] == "allow"
    frames.clear()
    bridge.observe(
        {
            "type": "tool.execution_start",
            "data": {
                "toolCallId": "search-1",
                "toolName": "tool_search_tool",
                "arguments": {"pattern": "^agnes-foundation-query$", "limit": 1},
            },
        }
    )
    assert frames[-1]["tool"] == "ToolSearch"
    discovered = await bridge.pre_tool(
        {"toolName": "tool_search_tool", "toolArgs": {"pattern": "^agnes-foundation-query$", "limit": 1}}, {}
    )
    assert discovered["permissionDecision"] == "allow"
    assert not any(frame["type"] == "approval_request" for frame in frames)
    bridge.observe(
        {"type": "tool.execution_start", "data": {"toolCallId": "read-1", "toolName": "agnes-catalog", "arguments": {}}}
    )
    allowed = await bridge.pre_tool({"toolName": "agnes-catalog", "toolArgs": {}}, {})
    assert allowed["permissionDecision"] == "allow"
    bridge.observe(
        {
            "type": "tool.execution_start",
            "data": {"toolCallId": "write-1", "toolName": "agnes-foundation-artifact_delete", "arguments": {"id": "x"}},
        }
    )
    frames.clear()
    pending = asyncio.create_task(
        bridge.pre_tool({"toolName": "agnes-foundation-artifact_delete", "toolArgs": {"id": "x"}}, {})
    )
    while not frames:
        await asyncio.sleep(0)
    request = frames[-1]
    assert request["type"] == "approval_request"
    assert request["tool_use_id"] == "write-1"
    assert _control(
        {
            "type": "approval_decision",
            "request_id": request["request_id"],
            "decision": "deny",
            "change": "use the 2025 table instead",
        },
        gate,
        None,
    )
    denied = await pending
    assert denied["permissionDecision"] == "deny"
    assert "use the 2025 table instead" in denied["permissionDecisionReason"]
    over_budget = await bridge.pre_tool({"toolName": "tool_search_tool", "toolArgs": {"pattern": "query"}}, {})
    assert over_budget["permissionDecision"] == "deny"
    assert frames[-2]["type"] == "confirmation_required"
    assert frames[-2]["reason"] == "tool_call_budget"
    assert frames[-1] == {
        "type": "tool_denied",
        "turn_id": frames[-1]["turn_id"],
        "tool": "tool_search_tool",
        "reason": "tool_call_budget",
    }


@pytest.mark.anyio
@pytest.mark.parametrize("fast", [False, True])
async def test_copilot_plan_mode_uses_the_plan_card_and_returns_a_requested_change(tmp_path, fast):
    from copilot import ToolInvocation

    from app.chat.copilot_runtime import _plan_tools

    frames = []
    gate = ApprovalGate(frames.append, tmp_path / "absent", enabled=True, timeout_seconds=2)
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, TurnStopSignal(), 16, fast_conversation=fast)
    bridge.background_runs = True
    bridge.subagent_types = frozenset({"general-purpose"})
    bridge.native_session_id = "native"
    bridge.begin("t", *(("claude-haiku-5-5", "low") if fast else ("claude-opus-5-5", "high")))
    enter, leave = _plan_tools(bridge)
    root = {"sessionId": "native"}
    child = {"sessionId": "native", "agentId": "c", "parentAgentId": "native", "agentType": "general-purpose"}
    for name, arguments in (
        ("EnterPlanMode", {}),
        ("ExitPlanMode", {"plan": "p"}),
        ("agnes_background_run", {"goal": "g"}),
    ):
        refused = await bridge.pre_tool({**child, "toolName": name, "toolArgs": arguments}, {})
        assert refused["permissionDecision"] == "deny"
    forged = ToolInvocation(session_id="native", tool_call_id="forged", tool_name="EnterPlanMode", arguments={})
    forged.agent_id = "c"
    assert (await enter.handler(forged)).result_type == "denied"
    assert not bridge.plan_mode

    def start(call_id, name, arguments):
        bridge.observe(
            {"type": "tool.execution_start", "data": {"toolCallId": call_id, "toolName": name, "arguments": arguments}}
        )
        return ToolInvocation(session_id="native", tool_call_id=call_id, tool_name=name, arguments=arguments)

    early = await bridge.pre_tool({**root, "toolName": "ExitPlanMode", "toolArgs": {"plan": "p"}}, {})
    assert early["permissionDecision"] == "deny"
    assert (await bridge.pre_tool({**root, "toolName": "EnterPlanMode", "toolArgs": {}}, {}))[
        "permissionDecision"
    ] == "allow"
    assert "plan mode" in (await enter.handler(start("enter-1", "EnterPlanMode", {}))).text_result_for_llm
    assert bridge.plan_mode
    background = await bridge.pre_tool({**root, "toolName": "agnes_background_run", "toolArgs": {"goal": "g"}}, {})
    assert background["permissionDecision"] == "deny"
    assert "plan mode" in background["permissionDecisionReason"]
    assert not any(frame["type"] == "approval_request" for frame in frames)

    plan = "1. Read the sales table.\n2. Build the report."
    first = start("plan-1", "ExitPlanMode", {"plan": plan})
    frames.clear()
    pending = asyncio.create_task(bridge.pre_tool({**root, "toolName": "ExitPlanMode", "toolArgs": {"plan": plan}}, {}))
    while not frames:
        await asyncio.sleep(0)
    request = frames[-1]
    assert (request["type"], request["tool"], request["plan"], request["tool_use_id"]) == (
        "approval_request",
        "ExitPlanMode",
        plan,
        "plan-1",
    )
    assert _control(
        {
            "type": "approval_decision",
            "request_id": request["request_id"],
            "decision": "deny",
            "change": "use the 2025 table",
        },
        gate,
        None,
    )
    denied = await pending
    assert denied == {
        "permissionDecision": "deny",
        "permissionDecisionReason": runner.plan_change_message("use the 2025 table"),
    }
    assert (await leave.handler(first)).result_type == "denied"
    assert bridge.plan_mode

    revised = "1. Read the 2025 sales table.\n2. Build the report."
    second = start("plan-2", "ExitPlanMode", {"plan": revised})
    frames.clear()
    pending = asyncio.create_task(
        bridge.pre_tool({**root, "toolName": "ExitPlanMode", "toolArgs": {"plan": revised}}, {})
    )
    while not frames:
        await asyncio.sleep(0)
    assert frames[-1]["plan"] == revised
    gate.resolve(frames[-1]["request_id"], "allow")
    assert (await pending)["permissionDecision"] == "allow"
    approved = await leave.handler(second)
    assert approved.result_type == "success"
    assert "approved" in approved.text_result_for_llm
    assert not bridge.plan_mode

    await enter.handler(start("enter-2", "EnterPlanMode", {}))
    assert bridge.plan_mode
    third = start("plan-3", "ExitPlanMode", {"plan": revised})
    frames.clear()
    pending = asyncio.create_task(
        bridge.pre_tool({**root, "toolName": "ExitPlanMode", "toolArgs": {"plan": revised}}, {})
    )
    while not frames:
        await asyncio.sleep(0)
    gate.resolve(frames[-1]["request_id"], "deny")
    rejected = await pending
    assert rejected["permissionDecision"] == "deny"
    assert not bridge.plan_mode
    assert (await leave.handler(third)).result_type == "denied"


@pytest.mark.anyio
async def test_copilot_mcp_gate_pairs_overlapping_server_names_by_execution(tmp_path):
    frames = []
    gate = ApprovalGate(frames.append, tmp_path / "absent", enabled=True, timeout_seconds=2)
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, TurnStopSignal(), 4)
    bridge.mcp_servers = frozenset({"plugin_p_db", "plugin_p_db-admin"})
    bridge.begin("t", "claude-opus-5-5", "high")

    def start(call_id, server, tool):
        bridge.observe(
            {
                "type": "tool.execution_start",
                "data": {
                    "toolCallId": call_id,
                    "toolName": "plugin_p_db-admin-stats",
                    "mcpServerName": server,
                    "mcpToolName": tool,
                    "arguments": {"q": 1},
                },
            }
        )

    start("db-1", "plugin_p_db", "admin-stats")
    frames.clear()
    pending = asyncio.create_task(bridge.pre_tool({"toolName": "plugin_p_db-admin-stats", "toolArgs": {"q": 1}}, {}))
    while not frames:
        await asyncio.sleep(0)
    assert frames[-1]["type"] == "approval_request"
    assert frames[-1]["tool_use_id"] == "db-1"
    assert frames[-1]["command"].startswith("plugin_p_db.admin-stats(")
    gate.resolve(frames[-1]["request_id"], "allow")
    assert (await pending)["permissionDecision"] == "allow"

    start("db-2", "plugin_p_db", "admin-stats")
    start("admin-2", "plugin_p_db-admin", "stats")
    frames.clear()
    ambiguous = await bridge.pre_tool({"toolName": "plugin_p_db-admin-stats", "toolArgs": {"q": 1}}, {})
    assert ambiguous["permissionDecision"] == "deny"
    assert not any(frame["type"] == "approval_request" for frame in frames)


def _passthrough_bridge(tmp_path, monkeypatch):
    from app.chat.copilot_runtime import _session_options

    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:8765/agnes-api")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    monkeypatch.setenv("AGNES_ACTION_MODE", "0")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    record = [{"matcher": "mcp__agnes__.*", "hooks": [{"type": "command", "command": "cat >> hooks.log"}]}]
    _hook_plugin(tmp_path, {"PreToolUse": record, "PostToolUse": record, "PostToolUseFailure": record}, {})
    frames = []
    gate = ApprovalGate(frames.append, tmp_path / "absent", enabled=True, timeout_seconds=2)
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, TurnStopSignal(), 8)
    _session_options(bridge, tmp_path, ("claude-haiku-5-5", "low"), include_restore=False, context="c")
    bridge.mcp_servers = frozenset({"agnes"})
    bridge.begin("t", "claude-opus-5-5", "high")

    def start(call_id, tool_name, server, tool):
        bridge.observe(
            {
                "type": "tool.execution_start",
                "data": {
                    "toolCallId": call_id,
                    "toolName": tool_name,
                    "mcpServerName": server,
                    "mcpToolName": tool,
                    "arguments": {"q": 1},
                },
            }
        )

    async def decide(tool_name):
        frames.clear()
        pending = asyncio.create_task(bridge.pre_tool({"toolName": tool_name, "toolArgs": {"q": 1}}, {}))
        async with asyncio.timeout(30):
            while not pending.done() and not any(frame["type"] == "approval_request" for frame in frames):
                await asyncio.sleep(0)
        request = next((frame for frame in frames if frame["type"] == "approval_request"), {})
        if request:
            gate.resolve(request["request_id"], "allow")
        return request.get("tool_use_id"), request.get("command", ""), (await pending)["permissionDecision"]

    def hooked():
        text, entries, decoder = (tmp_path / "hooks.log").read_text(), [], json.JSONDecoder()
        while text.strip():
            entry, end = decoder.raw_decode(text.lstrip())
            text = text.lstrip()[end:]
            entries.append((entry["hook_event_name"], entry["tool_name"]))
        return entries

    return bridge, frames, start, decide, hooked


@pytest.mark.anyio
async def test_copilot_mcp_gate_pairs_a_dotted_passthrough_call_under_its_real_name(tmp_path, monkeypatch):
    bridge, frames, start, decide, hooked = _passthrough_bridge(tmp_path, monkeypatch)

    start("crm-1", "agnes-Src-tool", "agnes", "Src.tool")
    assert frames[-1]["type"] == "tool_call"
    assert frames[-1]["tool"] == "mcp__agnes__Src.tool"

    call = {"toolName": "agnes-Src-tool", "toolArgs": {"q": 1}}
    tool_use_id, command, decision = await decide("agnes-Src-tool")
    assert (tool_use_id, decision) == ("crm-1", "allow")
    assert command.startswith("Src.tool(")
    await bridge.post_tool({**call, "toolResult": {"rows": []}}, {})
    await bridge.post_tool({**call, "error": "boom"}, {})
    assert hooked() == [
        ("PreToolUse", "mcp__agnes__Src.tool"),
        ("PostToolUse", "mcp__agnes__Src.tool"),
        ("PostToolUseFailure", "mcp__agnes__Src.tool"),
    ]

    start("other-1", "other-Src-tool", "other", "Src.tool")
    assert frames[-1]["tool"] == "unauthorized_tool"
    start("found-1", "agnes-foundation-Src-tool", "agnes-foundation", "Src.tool")
    assert frames[-1]["tool"] == "unauthorized_tool"
    start("mismatch-1", "Bash", "agnes", "Src.tool")
    assert frames[-1]["tool"] == "unauthorized_tool"


@pytest.mark.anyio
async def test_copilot_mcp_gate_denies_passthrough_calls_whose_real_names_differ(tmp_path, monkeypatch):
    from app.chat import copilot_runtime

    monkeypatch.setattr(copilot_runtime, "_PAIRING_WAIT_SECONDS", 0.05)
    bridge, frames, start, decide, hooked = _passthrough_bridge(tmp_path, monkeypatch)
    call = {"toolName": "agnes-A-b-c", "toolArgs": {"q": 1}}

    def complete(call_id):
        bridge.observe({"type": "tool.execution_complete", "data": {"toolCallId": call_id, "result": {}}})

    start("same-1", "agnes-A-b-c", "agnes", "A.b-c")
    start("same-2", "agnes-A-b-c", "agnes", "A.b-c")
    assert [(await decide("agnes-A-b-c"))[::2] for _ in range(2)] == [("same-1", "allow"), ("same-2", "allow")]
    await bridge.post_tool({**call, "toolResult": {}}, {})
    assert hooked()[-1] == ("PostToolUse", "mcp__agnes__A.b-c")

    start("right-1", "agnes-A-b-c", "agnes", "A-b.c")
    assert await decide("agnes-A-b-c") == (None, "", "deny")
    assert frames[-1] == {"type": "tool_denied", "turn_id": "t", "tool": "agnes-A-b-c", "reason": "unpaired"}

    complete("same-1")
    complete("same-2")
    tool_use_id, command, decision = await decide("agnes-A-b-c")
    assert (tool_use_id, decision) == ("right-1", "allow")
    assert command.startswith("A-b.c(")
    await bridge.post_tool({**call, "toolResult": {}}, {})
    assert hooked()[-1] == ("PostToolUse", "mcp__agnes__A-b-c")
    complete("right-1")

    start("left-2", "agnes-A-b-c", "agnes", "A.b-c")
    start("right-2", "agnes-A-b-c", "agnes", "A-b.c")
    assert await decide("agnes-A-b-c") == (None, "", "deny")


def test_copilot_subagent_tools_offer_a_dotted_passthrough_tool():
    from app.chat.copilot_runtime import _custom_agents, _disallowed_rules

    files = [
        {"name": "crm", "description": "d", "prompt": "p", "tools": "mcp__agnes__Src.tool, mcp__agnes__catalog"},
        {"name": "blocked", "description": "d", "prompt": "p", "tools": "mcp__agnes__Src.tool, mcp__agnes__catalog"},
        {"name": "other", "description": "d", "prompt": "p", "tools": "mcp__plugin_p_db__Src.tool"},
    ]
    denials = {"blocked": _disallowed_rules("mcp__agnes__Src.tool")}
    servers = frozenset({"agnes", "plugin_p_db"})

    assert [agent["tools"] for agent in _custom_agents(files, denials, servers)] == [
        ["agnes-Src-tool", "agnes-catalog"],
        ["agnes-catalog"],
        [],
    ]


@pytest.mark.anyio
async def test_copilot_questions_carry_several_answers_and_a_dismissal_continues_the_turn(tmp_path):
    frames = []
    signal = TurnStopSignal()
    questions = QuestionGate(frames.append, timeout_seconds=2, stop_signal=signal)
    bridge = CopilotBridge(frames.append, tmp_path, None, questions, signal, 3)
    bridge.begin("question-turn", "claude-sonnet-5-5", "low")
    asked = [
        {
            "question": "Which regions?",
            "header": "Regions",
            "multiSelect": True,
            "options": [{"label": "EU", "description": "Europe"}, {"label": "US", "description": "Americas"}],
        },
        {
            "question": "Which period?",
            "header": "Period",
            "multiSelect": False,
            "options": [{"label": "Q3", "description": ""}, {"label": "Q4", "description": "Latest"}],
        },
    ]

    async def answer(outcome):
        count = len(frames)
        pending = asyncio.create_task(bridge.ask(SimpleNamespace(arguments={"questions": asked})))
        while len(frames) == count:
            await asyncio.sleep(0)
        assert frames[-1]["type"] == "question_request" and frames[-1]["questions"] == asked
        questions.resolve(frames[-1]["request_id"], outcome)
        return (await pending).text_result_for_llm

    text = await answer({"Which regions?": "EU, US", "Which period?": "Čtvrtletí 4"})
    assert '"Which regions?"="EU, US"' in text and '"Which period?"="Čtvrtletí 4"' in text
    assert await answer(None) == runner.QUESTION_DISMISSED_MESSAGE
    assert await answer("unattended") == runner.QUESTION_UNATTENDED_MESSAGE
    assert not signal.stop_requested.is_set()


def test_copilot_instructions_follow_claude_code_imports_and_rules(tmp_path, monkeypatch):
    from app.chat.copilot_runtime import _read_context, _session_context_files

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    session = tmp_path / "session"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (session / "docs").mkdir(parents=True)
    (workspace / "CLAUDE.md").write_text(
        "Delivered workspace instructions\n@docs/extra.md\nSee `@docs/span.md`\n"
        "```\n@docs/block.md\n```\n@../private.md\n<!-- hidden note -->\n"
    )
    (session / "docs" / "extra.md").write_text("Imported marker\n@more.md\n@../../workspace/sibling.md\n")
    (session / "docs" / "more.md").write_text("Nested import marker\n")
    (session / "docs" / "span.md").write_text("Span marker")
    (session / "docs" / "block.md").write_text("Block marker")
    (workspace / "sibling.md").write_text("Sibling marker")
    rules = session / ".claude" / "rules"
    rules.mkdir(parents=True)
    (session / "CLAUDE.md").symlink_to(workspace / "CLAUDE.md")
    (session / ".claude" / "CLAUDE.local.md").write_text("Not a Claude Code memory file")
    (rules / "agent_memory.md").write_text("Scoped agent memory")
    (rules / "python.md").write_text('---\npaths:\n  - "src/**/*.{py,pyi}"\n---\nPython rule marker\n')
    (session / "src" / "pkg").mkdir(parents=True)
    (session / "src" / "pkg" / "app.py").write_text("print(1)")
    (session / "src" / "CLAUDE.md").write_text("Nested directory marker")
    outside = tmp_path / "private.md"
    outside.write_text("Unrelated material must stay out")
    (rules / "escaped.md").symlink_to(outside)
    bridge = CopilotBridge(lambda frame: None, session, None, None, TurnStopSignal(), 4)
    content = _session_context_files(bridge, session, include_restore=False)[0]
    assert content.startswith("Codebase and user instructions are shown below.")
    assert f"Contents of {session / 'CLAUDE.md'} (project instructions, checked into the codebase):" in content
    for marker in (
        "Delivered workspace instructions",
        "Imported marker",
        "Nested import marker",
        "Scoped agent memory",
    ):
        assert marker in content
    for marker in (
        "Span marker",
        "Block marker",
        "Sibling marker",
        "Unrelated material",
        "hidden note",
        "Not a Claude Code",
        "Python rule",
    ):
        assert marker not in content
    assert f"- {rules / 'python.md'} (applies to src/**/*.{{py,pyi}})" in content
    added = bridge.instructions_for("Bash", {"command": "cat src/pkg/app.py | head"}, {})
    assert f"Contents of {rules / 'python.md'}:\n\nPython rule marker" in added
    assert "Nested directory marker" in added
    assert bridge.instructions_for("Bash", {"command": "wc -l ./src/pkg/app.py"}, {}) == ""
    assert "Python rule marker" in bridge.instructions_for("Read", {"path": "src/pkg/app.py"}, {"agentId": "sub"})
    from io import StringIO
    from pathlib import Path

    class BoundedFile(StringIO):
        def read(self, size=-1):
            assert size == 17
            return super().read(size)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "open", lambda *args, **kwargs: BoundedFile("x" * 100))
        assert _read_context(session / "CLAUDE.md", workspace, 17) == "x" * 17


def test_copilot_instructions_drop_html_comments_as_claude_code_does(tmp_path):
    from app.chat.copilot_instructions import load_instructions

    (tmp_path / "CLAUDE.md").write_text(
        "A1 <!-- c1 --> keep-A1\n<!-- c2 --> keep-A2\nkeep-A3\n<!-- c3 -->\nkeep-A4\n  <!-- c4 -->  \n"
        "<!--\nmulti c5\n-->\nkeep-A5 <!-- c6\nspans --> keep-A6\n```\n<!-- incode -->\n```\n"
        "`<!-- inspan -->` keep-A7\n<!-- c7 --><!-- c8 -->\nend\n"
    )
    text = load_instructions(tmp_path, tmp_path / "home").text
    assert text.split("checked into the codebase):\n\n", 1)[1] == (
        "A1 <!-- c1 --> keep-A1\n keep-A2\nkeep-A3\nkeep-A4\n  <!-- c4 -->  \nkeep-A5 <!-- c6\nspans --> keep-A6\n"
        "```\n<!-- incode -->\n```\n`<!-- inspan -->` keep-A7\nend"
    )
    (tmp_path / "CLAUDE.md").write_text(
        "<!-- note --> Keep amounts in EUR.\nAlways cite sources.\n<!-- another note -->\nAfterwards."
    )
    text = load_instructions(tmp_path, tmp_path / "home").text
    assert "Keep amounts in EUR.\nAlways cite sources.\nAfterwards." in text
    (tmp_path / "docs").mkdir()
    for name in ("inline", "after"):
        (tmp_path / "docs" / f"{name}.md").write_text(f"Imported {name} marker")
    (tmp_path / "CLAUDE.md").write_text("see <!-- @docs/inline.md --> here\n<!-- c --> @docs/after.md\n")
    text = load_instructions(tmp_path, tmp_path / "home").text
    assert "Imported after marker" in text and "Imported inline marker" not in text


def _scoped_workspace(tmp_path, **bodies):
    rules = tmp_path / ".claude" / "rules"
    rules.mkdir(parents=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print(1)")
    for name, body in bodies.items():
        (rules / f"{name}.md").write_text("---\npaths: src/**\n---\n" + body)
    return rules, tmp_path / "src" / "app.py"


def test_copilot_scoped_rule_imports_load_like_unconditional_ones(tmp_path):
    from app.chat.copilot_instructions import load_instructions

    rules, touched = _scoped_workspace(tmp_path, a="Scoped EUR\n@../../guidance.md\n")
    (tmp_path / "guidance.md").write_text("Imported guidance marker")
    instructions = load_instructions(tmp_path, tmp_path / "home")
    assert f"Contents of {tmp_path / 'guidance.md'} (project instructions" in instructions.text
    assert "Scoped EUR" not in instructions.text
    from app.chat.copilot_instructions import Delivery

    assert "Scoped EUR\n@../../guidance.md" in instructions.context_for([touched], Delivery())


def _rule(paths, body):
    return (f"---\npaths: {paths}\n---\n" if paths else "") + body + "\n"


@pytest.mark.parametrize(
    ("delivered_first", "edits", "calls", "expected"),
    [
        pytest.param(True, [("r", "docs/**", "R-V2")], [[]], ["R-V2"], id="delivered-moved-unrelated-call"),
        pytest.param(
            True, [("r", "docs/**", "R-V2")], [[], ["docs/guide.md"]], ["R-V2"], id="delivered-moved-then-new-scope"
        ),
        pytest.param(True, [("r", None, "R-V2")], [[]], ["R-V2"], id="delivered-unscoped"),
        pytest.param(True, [("r", "src/**", "R-V2")], [[]], ["R-V2"], id="delivered-content-changed"),
        pytest.param(True, [], [["src/app.py"]], [], id="delivered-unchanged-touched-again"),
        pytest.param(True, [("r", "delete", "")], [["src/app.py"]], [], id="delivered-deleted"),
        pytest.param(
            False, [("r", "docs/**", "R-V2")], [["docs/guide.md"]], ["R-V2"], id="undelivered-rescoped-to-touched"
        ),
        pytest.param(False, [("n", "docs/**", "N-NEW")], [["docs/guide.md"]], ["N-NEW"], id="new-rule-mid-session"),
        pytest.param(False, [("r", None, "R-V2")], [["lib/l.py"], ["src/app.py"]], [], id="undelivered-unscoped"),
        pytest.param(False, [], [["docs/guide.md"]], [], id="undelivered-not-matched"),
    ],
)
def test_copilot_scoped_rule_delivery_follows_the_rule_on_disk(tmp_path, delivered_first, edits, calls, expected):
    from app.chat.copilot_instructions import Delivery, load_instructions

    rules = tmp_path / ".claude" / "rules"
    rules.mkdir(parents=True)
    for name in ("src/app.py", "docs/guide.md", "lib/l.py"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("x")
    (rules / "r.md").write_text(_rule("src/**" if delivered_first else "lib/**", "R-V1"))
    instructions = load_instructions(tmp_path, tmp_path / "home")
    state = Delivery()
    if delivered_first:
        assert "R-V1" in instructions.context_for([tmp_path / "src" / "app.py"], state)
    for name, paths, body in edits:
        if paths == "delete":
            (rules / f"{name}.md").unlink()
        else:
            (rules / f"{name}.md").write_text(_rule(paths, body))
    out = [instructions.context_for([tmp_path / touched for touched in call], state) for call in calls]
    delivered = "\n".join(out)
    for marker in ("R-V1", "R-V2", "N-NEW"):
        assert delivered.count(marker) == (1 if marker in expected else 0)
    if edits and edits[0][1] == "delete":
        assert rules / "r.md" not in state.delivered


def test_copilot_scoped_rules_share_one_budget_and_wait_when_it_runs_out(tmp_path):
    from app.chat.copilot_instructions import load_instructions

    rules, touched = _scoped_workspace(tmp_path, b="b" * 80_000, c="c" * 80_000, d="d" * 80_000)
    instructions = load_instructions(tmp_path, tmp_path / "home")
    from app.chat.copilot_instructions import Delivery

    state = Delivery()
    first = instructions.context_for([touched], state)
    assert len(first) <= 200_000
    assert "b" * 80_000 in first and "c" * 80_000 in first and "d" * 80_000 not in first
    assert rules / "d.md" not in state.delivered
    assert "d" * 80_000 in instructions.context_for([], state)
    assert instructions.context_for([], state) == ""


@pytest.mark.parametrize(
    "paths", ['"src/' + "{a,b}" * 30 + '*"', "\n" + "".join(f'  - "src/f{index}.py"\n' for index in range(257))]
)
def test_copilot_rule_paths_that_expand_too_far_fail_closed(tmp_path, caplog, paths):
    from app.chat.copilot_instructions import Delivery, _expand_braces, load_instructions

    rules = tmp_path / ".claude" / "rules"
    rules.mkdir(parents=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "f0.py").write_text("x")
    (tmp_path / "src" / "a.py").write_text("x")
    (rules / "bomb.md").write_text(f"---\npaths: {paths}\n---\nBomb rule marker\n")
    assert _expand_braces("src/" + "{a,b}" * 30 + "*") is None
    assert _expand_braces("src/a.py", 0) is None
    instructions = load_instructions(tmp_path, tmp_path / "home")
    assert "Bomb rule marker" not in instructions.text
    assert instructions.context_for([tmp_path / "src" / "f0.py", tmp_path / "src" / "a.py"], Delivery()) == ""
    assert "bomb.md" in caplog.text and "never applied" in caplog.text


@pytest.mark.anyio
async def test_copilot_runs_project_mcp_servers_and_settings_hooks_behind_agnes_gates(tmp_path, monkeypatch):
    from app.chat.copilot_runtime import _session_options

    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:8765/agnes-api")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    monkeypatch.setenv("AGNES_ACTION_MODE", "0")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DEMO_TOKEN", "t0k")
    monkeypatch.setattr(runner, "_browser_mcp_server", lambda: None)
    server = {"command": "python3", "args": ["server.py", "${DEMO_TOKEN}", "${MISSING:-fallback}"]}
    (tmp_path / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "demo": server,
                    "agnes": server,
                    "plugin_x": server,
                    "off": server,
                    "remote": {"type": "http", "url": "https://mcp.example.test/${DEMO_TOKEN}"},
                }
            }
        )
    )
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.local.json").write_text(json.dumps({"disabledMcpjsonServers": ["off"]}))
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [{"type": "command", "command": "echo settings refused >&2; exit 2"}],
                        }
                    ],
                    "Stop": [{"hooks": [{"type": "command", "command": "true"}]}],
                }
            }
        )
    )
    frames = []
    gate = ApprovalGate(frames.append, tmp_path / "absent", enabled=True, timeout_seconds=2)
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, TurnStopSignal(), 8)
    options, _ = _session_options(bridge, tmp_path, ("claude-haiku-5-5", "low"), include_restore=False, context="c")
    project = {name: config for name, config in options["mcp_servers"].items() if name in {"demo", "remote", "off"}}
    assert set(project) == {"demo", "remote"} and "plugin_x" not in options["mcp_servers"]
    assert project["demo"]["args"] == ["server.py", "t0k", "fallback"] and project["demo"]["type"] == "local"
    assert project["demo"]["working_directory"] == str(tmp_path)
    assert project["remote"]["url"] == "https://mcp.example.test/t0k"
    assert options["mcp_servers"]["agnes"] != {**server, "type": "local"}
    assert bridge.plugin_hooks.hooks.skipped == {"settings": ("Stop",)}
    bridge.begin("t", "claude-opus-5-5", "high")
    assert await bridge.pre_tool({"toolName": "bash", "toolArgs": {"command": "ls"}}, {}) == {
        "permissionDecision": "deny",
        "permissionDecisionReason": "settings refused",
    }
    bridge.observe(
        {
            "type": "tool.execution_start",
            "data": {
                "toolCallId": "d-1",
                "toolName": "demo-echo",
                "mcpServerName": "demo",
                "mcpToolName": "echo",
                "arguments": {"text": "hi"},
            },
        }
    )
    frames.clear()
    pending = asyncio.create_task(bridge.pre_tool({"toolName": "demo-echo", "toolArgs": {"text": "hi"}}, {}))
    while not frames:
        await asyncio.sleep(0)
    assert frames[-1]["type"] == "approval_request" and frames[-1]["tool_use_id"] == "d-1"
    gate.resolve(frames[-1]["request_id"], "allow")
    assert (await pending)["permissionDecision"] == "allow"


def test_copilot_reports_an_exhausted_context_in_the_run_facts(tmp_path):
    frames = []
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.begin("full-turn", "claude-haiku-5-5", "low")
    bridge.observe({"type": "session.error", "data": {"errorType": "context_limit", "message": "too long"}})
    bridge.observe({"type": "session.idle", "data": {}})
    bridge.finish()
    assert next(frame["facts"] for frame in frames if frame["type"] == "run_end")["context_exhausted"] is True
    frames.clear()
    bridge.begin("next-turn", "claude-haiku-5-5", "low")
    bridge.observe({"type": "session.error", "data": {"errorType": "rate_limit", "message": "slow down"}})
    bridge.observe({"type": "session.idle", "data": {}})
    bridge.finish()
    assert next(frame["facts"] for frame in frames if frame["type"] == "run_end")["context_exhausted"] is False
    retry = {"errorType": "query", "message": "No response was returned. Send your message again to retry."}
    for leading in (
        [{"type": "session.warning", "data": {"warningType": "compaction_static_context_blocked", "message": "x"}}],
        [{"type": "session.usage_info", "data": {"currentTokens": 439377, "tokenLimit": 128000}}],
        [
            {"type": "session.usage_info", "data": {"currentTokens": 3421, "tokenLimit": 128000}},
            {
                "type": "model.call_failure",
                "data": {
                    "errorType": "invalid_request_error",
                    "errorMessage": '{"message":"prompt is too long: 250000 tokens > 200000 maximum"}',
                },
            },
            {"type": "session.usage_info", "data": {"currentTokens": 3421, "tokenLimit": 115200}},
        ],
    ):
        frames.clear()
        bridge.begin("copilot-turn", "claude-haiku-5-5", "low")
        for event in [*leading, {"type": "session.error", "data": retry}, {"type": "session.idle", "data": {}}]:
            bridge.observe(event)
        bridge.finish()
        assert next(frame["facts"] for frame in frames if frame["type"] == "run_end")["context_exhausted"] is True
        assert next(frame["kind"] for frame in frames if frame["type"] == "error") == "context_exhausted"


@pytest.mark.anyio
async def test_copilot_retires_exited_shell_descendants_before_terminal(tmp_path):
    import shlex
    import sys
    from types import SimpleNamespace

    bridge = CopilotBridge(
        lambda frame: None, tmp_path, ApprovalGate(lambda frame: None, tmp_path / "missing"), None, TurnStopSignal(), 3
    )
    bridge.begin("t", "claude-opus-5-5", "high")
    await bridge.bash(
        SimpleNamespace(
            arguments={"command": "sleep 120 >/dev/null 2>&1 & printf '%s' $! > child.pid"}, tool_call_id="shell-1"
        )
    )
    child = int((tmp_path / "child.pid").read_text())
    try:
        os.kill(child, 0)
        assert bridge.process_groups
        await bridge.cleanup_processes()
        with pytest.raises(ProcessLookupError):
            os.kill(child, 0)
        assert not bridge.process_groups
        spawning = asyncio.create_task(
            bridge.bash(
                SimpleNamespace(arguments={"command": "sleep 120 >/dev/null 2>&1 & wait"}, tool_call_id="shell-2")
            )
        )
        async with asyncio.timeout(2):
            while not bridge.spawning:
                await asyncio.sleep(0)
        bridge.cancelled = True
        await bridge.cleanup_processes()
        assert (await spawning).result_type == "denied"
        assert not bridge.process_groups
        bridge.begin("stopped-shell", "claude-haiku-5-5", "low")
        barrier = tmp_path / "release.fifo"
        os.mkfifo(barrier)
        program = (
            "import os\nfrom pathlib import Path\n"
            "child = os.fork()\n"
            "if child == 0:\n"
            "    os.read(os.open('release.fifo', os.O_RDONLY), 1)\n"
            "    os._exit(0)\n"
            "Path('parent-child.tmp').write_text(str(os.getpid()) + ' ' + str(child))\n"
            "Path('parent-child.tmp').replace('parent-child.pids')\n"
            "os.waitpid(child, 0)\n"
        )
        executing = asyncio.create_task(
            bridge.bash(
                SimpleNamespace(
                    arguments={"command": f"exec {shlex.quote(sys.executable)} -c {shlex.quote(program)}"},
                    tool_call_id="shell-stop",
                )
            )
        )
        async with asyncio.timeout(5):
            while not (tmp_path / "parent-child.pids").exists():
                await asyncio.sleep(0)
        parent_pid, child_pid = map(int, (tmp_path / "parent-child.pids").read_text().split())
        os.kill(parent_pid, 0)
        os.kill(child_pid, 0)

        async def abort():
            bridge.observe({"type": "session.idle", "data": {}})

        await bridge.stop(SimpleNamespace(abort=abort), "cancel_requested")
        await executing
        for pid in (parent_pid, child_pid):
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
        descriptor = os.open(barrier, os.O_RDWR | os.O_NONBLOCK)
        os.write(descriptor, b"release")
        os.close(descriptor)
        assert not bridge.process_groups
    finally:
        try:
            os.kill(child, signal.SIGKILL)
        except ProcessLookupError:
            pass


@pytest.mark.anyio
async def test_copilot_action_mode_refuses_native_and_foundation_tools(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("AGNES_ACTION_MODE", "1")
    frames = []
    gate = ApprovalGate(frames.append, tmp_path / "missing")
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, TurnStopSignal(), 3)
    bridge.begin("t", "claude-opus-5-5", "high")
    for name in ("bash", "ask_user", "skill", "tool_search_tool", "agnes-foundation-catalog"):
        denied = await bridge.pre_tool({"toolName": name, "toolArgs": {}}, {})
        assert denied["permissionDecision"] == "deny"
    result = await bridge.bash(SimpleNamespace(arguments={"command": "touch escaped-action"}, tool_call_id="shell-1"))
    assert result.result_type == "denied"
    assert not (tmp_path / "escaped-action").exists()


@pytest.mark.anyio
async def test_copilot_mcp_gate_pairs_identical_and_late_calls_and_counts_unpaired(tmp_path, monkeypatch):
    from app.chat import copilot_runtime

    monkeypatch.setattr(copilot_runtime, "_PAIRING_WAIT_SECONDS", 0.05)
    frames = []
    stop = TurnStopSignal()
    gate = ApprovalGate(frames.append, tmp_path / "absent", enabled=True, timeout_seconds=2)
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, stop, 6)
    bridge.mcp_servers = frozenset({"agnes"})
    bridge.begin("t", "claude-opus-5-5", "high")
    payload = {"toolName": "agnes-catalog", "toolArgs": {"q": "same"}}

    def event(ident):
        return {
            "type": "tool.execution_start",
            "data": {"toolCallId": ident, "toolName": payload["toolName"], "arguments": payload["toolArgs"]},
        }

    def start(ident):
        bridge.observe(event(ident))

    assert (await bridge.pre_tool(payload, {}))["permissionDecision"] == "deny"
    assert bridge.diagnostics["unpaired_tool_calls"] == 1
    start("call-1")
    start("call-2")
    assert (await bridge.pre_tool(payload, {}))["permissionDecision"] == "allow"
    assert bridge.approved_calls == {"call-1"}
    assert (await bridge.pre_tool(payload, {}))["permissionDecision"] == "allow"
    assert bridge.approved_calls == {"call-1", "call-2"}
    monkeypatch.setattr(copilot_runtime, "_PAIRING_WAIT_SECONDS", 30)
    loop = asyncio.get_running_loop()
    reader = threading.Timer(0.05, lambda: loop.call_soon_threadsafe(bridge.observe, event("call-3")))
    early = asyncio.create_task(bridge.pre_tool(payload, {}))
    reader.start()
    assert (await early)["permissionDecision"] == "allow"
    reader.join()
    assert bridge.approved_calls == {"call-1", "call-2", "call-3"}
    assert bridge.diagnostics["unpaired_tool_calls"] == 1
    held = asyncio.create_task(bridge.pre_tool(payload, {}))
    await asyncio.sleep(0)
    assert not held.done()
    stop.request_stop()
    async with asyncio.timeout(5):
        stopped = await held
    assert stopped["permissionDecisionReason"] == "Tool is not authorized for this session"
    start("call-4")
    assert bridge.approved_calls == {"call-1", "call-2", "call-3"}
    assert bridge.diagnostics["unpaired_tool_calls"] == 1
    assert not any(frame["type"] == "approval_request" for frame in frames)
    assert "denial" not in stopped
    assert [frame for frame in frames if frame["type"] == "tool_denied"] == [
        {"type": "tool_denied", "turn_id": "t", "tool": "agnes-catalog", "reason": "unpaired"},
        {"type": "tool_denied", "turn_id": "t", "tool": "agnes-catalog", "reason": "not_authorized"},
    ]
    assert bridge.diagnostics["tool_denials"] == 2


@pytest.mark.anyio
async def test_copilot_subagent_runs_under_the_main_gate_model_and_cannot_nest(tmp_path, monkeypatch):
    import httpx
    from copilot import CopilotRequestHandler

    from app.chat.copilot_runtime import _model_request_handler

    forwarded = []

    async def upstream(self, request, context):
        forwarded.append(dict(request.headers))
        return httpx.Response(200)

    monkeypatch.setattr(CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    frames = []
    gate = ApprovalGate(frames.append, tmp_path / "absent", enabled=True, timeout_seconds=2)
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, TurnStopSignal(), 10)
    bridge.mcp_servers = frozenset({"agnes"})
    bridge.native_session_id = "root"
    bridge.subagent_types = frozenset({"general-purpose", "kbl:reviewer"})
    bridge.begin("t", "claude-haiku-5-5", "low", routing={"max_changes": 3})
    task = {"agent_type": "kbl:reviewer", "name": "r", "description": "Review it", "prompt": "Go"}

    bridge.observe(
        {"type": "tool.execution_start", "data": {"toolCallId": "task-1", "toolName": "task", "arguments": task}}
    )
    assert frames[-1]["tool"] == "Task"
    assert frames[-1]["args"] == {"subagent_type": "kbl:reviewer", "description": "Review it", "prompt": "Go"}
    root = {"sessionId": "root", "toolName": "task"}
    assert (await bridge.pre_tool({**root, "toolArgs": task}, {}))["permissionDecision"] == "allow"
    for refused in (
        {"agent_type": "code-review"},
        {"mode": "background"},
        {"model": "claude-opus-5-5"},
        {"reasoning_effort": "high"},
        {"context_tier": "long_context"},
    ):
        assert (await bridge.pre_tool({**root, "toolArgs": {**task, **refused}}, {}))["permissionDecision"] == "deny"
    child = {"sessionId": "sub-1", "agentId": "sub-1", "parentAgentId": "root", "agentType": "kbl:reviewer"}
    nested = await bridge.pre_tool({**child, "toolName": "task", "toolArgs": task}, {})
    assert nested["permissionDecisionReason"] == "A subagent cannot start another subagent"

    write = {"id": "x"}
    bridge.observe(
        {
            "type": "tool.execution_start",
            "agentId": "sub-1",
            "data": {
                "toolCallId": "write-1",
                "toolName": "agnes-artifact_delete",
                "parentToolCallId": "task-1",
                "arguments": write,
            },
        }
    )
    frames.clear()
    pending = asyncio.create_task(
        bridge.pre_tool({**child, "toolName": "agnes-artifact_delete", "toolArgs": write}, {})
    )
    while not frames:
        await asyncio.sleep(0)
    assert frames[-1]["type"] == "approval_request"
    assert frames[-1]["tool_use_id"] == "write-1"
    gate.resolve(frames[-1]["request_id"], "deny")
    assert (await pending)["permissionDecision"] == "deny"
    bridge.observe({"type": "assistant.usage", "agentId": "sub-1", "data": {"inputTokens": 7, "outputTokens": 3}})
    assert (bridge.tokens_in, bridge.tokens_out) == (7, 3)

    async def model_request(parent, model="claude-haiku-5-5"):
        context = SimpleNamespace(
            parent_agent_id=parent,
            session_id="root",
            agent_id="sub-1",
            interaction_type="conversation-subagent",
            cancel_event=asyncio.Event(),
        )
        request = httpx.Request("POST", "http://127.0.0.1:8765/anthropic/v1/messages", json={"model": model})
        return (await _model_request_handler(bridge).send_request(request, context)).status_code

    assert await model_request("root") == 200
    assert forwarded[-1]["x-agnes-copilot-tier"] == "light"
    assert await model_request("sub-1") == 403
    assert len(forwarded) == 1
    bridge.begin("t2", "claude-haiku-5-5", "low", routing={"max_changes": 3})
    assert await model_request("root", model="claude-opus-5-5") == 403
    bridge.begin("t3", "claude-haiku-5-5", "low", routing={"max_changes": 3})
    bridge.subagent_types = frozenset()
    assert await model_request("root") == 403
    assert len(forwarded) == 1


@pytest.mark.anyio
async def test_copilot_request_guard_caps_before_upstream_and_checks_exact_model(tmp_path, monkeypatch):
    import httpx
    from copilot import CopilotRequestHandler

    from app.chat.copilot_runtime import _model_request_handler

    forwarded = []

    async def upstream(self, request, context):
        forwarded.append(request)
        return httpx.Response(200, json={"type": "message"})

    monkeypatch.setattr(CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    monkeypatch.setenv("AGNES_MAX_TURNS", "1")
    bridge = CopilotBridge(lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3)
    handler = _model_request_handler(bridge)

    def request(model="claude-opus-5-5", path="messages"):
        return httpx.Request(
            "POST", f"http://127.0.0.1:8765/anthropic/v1/{path}", json={"model": model, "messages": []}
        )

    assert (await handler.send_request(request(), None)).status_code == 403
    assert forwarded == []
    bridge.begin("t", "claude-opus-5-5", "high")
    responses = await asyncio.gather(handler.send_request(request(), None), handler.send_request(request(), None))
    assert sorted(response.status_code for response in responses) == [200, 429]
    assert len(forwarded) == 1
    assert bridge.cause == "max_turns"
    assert bridge.stop_signal.stop_requested.is_set()
    await handler.send_request(request(path="messages/count_tokens"), None)
    assert len(forwarded) == 2
    monkeypatch.setenv("AGNES_MAX_TURNS", "2")
    bridge.begin("t2", "claude-sonnet-5-5", "low")
    assert (await handler.send_request(request(model="claude-opus-5-5"), None)).status_code == 403
    assert len(forwarded) == 2
    assert bridge.max_model_calls == 2


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("wire", "wire_api", "path", "other_path"),
    [
        ("openai_completions", "completions", "/openai/chat/completions", "/openai/responses"),
        pytest.param(
            "openai_responses", "responses", "/openai/responses", "/openai/chat/completions", id="TEAG-1758-responses"
        ),
    ],
)
async def test_copilot_provider_wire_serves_only_the_turns_model_on_its_own_path(
    tmp_path, monkeypatch, wire, wire_api, path, other_path
):
    import httpx
    from copilot import CopilotRequestHandler

    from app.chat.copilot_runtime import _model_request_handler, _policy, _provider, _wire

    forwarded = []

    async def upstream(self, request, context):
        forwarded.append(str(request.url))
        return httpx.Response(200, json={"object": "chat.completion"})

    monkeypatch.setattr(CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    frame = {"model": "qwen-3", "reasoning_effort": None, "copilot_wire": wire}
    assert _provider(_wire(frame)) == {
        "type": "openai",
        "wire_api": wire_api,
        "base_url": "http://127.0.0.1:8765/openai",
        "api_key": "sk-dummy-broker",
    }
    for unsupported in ({"copilot_fast_conversation": True}, {"copilot_wire": "responses"}, {"model": "a b"}):
        with pytest.raises(ValueError):
            _policy({**frame, **unsupported})
    assert _policy({**frame, "copilot_routing": {"max_changes": 8}}) == ("qwen-3", None)

    async def status(url, model="qwen-3"):
        bridge = CopilotBridge(lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3)
        bridge.begin("t", *_policy(frame), wire=_wire(frame))
        request = httpx.Request("POST", url, json={"model": model, "messages": []})
        return (await _model_request_handler(bridge).send_request(request, None)).status_code

    relay = "http://127.0.0.1:8765"
    assert await status(relay + path) == 200
    assert await status(relay + path, model="another-model") == 403
    assert await status(relay + other_path) == 403
    assert await status(relay + "/anthropic/v1/messages") == 403
    assert await status(relay + "/openai/models") == 403
    assert forwarded == [relay + path]


@pytest.mark.anyio
@pytest.mark.parametrize("previous_trace", [False, True])
async def test_copilot_request_timing_keeps_the_entry_epoch_across_body_read(tmp_path, monkeypatch, previous_trace):
    import json
    import time

    import httpx
    from copilot import CopilotRequestHandler

    from app.chat.copilot_runtime import _model_request_handler

    entered, release = asyncio.Event(), asyncio.Event()
    forwarded = []

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            entered.set()
            await release.wait()
            yield json.dumps({"model": "claude-haiku-5-5"}).encode()

    async def upstream(self, request, context):
        forwarded.append(request)
        return httpx.Response(200, json={"input_tokens": 1})

    def trace(turn):
        return {
            "turn_id": turn,
            "origin_ns": time.monotonic_ns(),
            "points_ms": [],
            "counters": {"inference_handlers": 0, "count_token_handlers": 0},
        }

    monkeypatch.setattr(CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    bridge = CopilotBridge(lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3, fast_conversation=True)
    bridge.native_session_id = "timing-native"
    bridge.begin("previous-turn", "claude-haiku-5-5", "low")
    old = trace("previous-turn") if previous_trace else None
    bridge.turn_timing = old
    context = SimpleNamespace(
        parent_agent_id=None, session_id="timing-native", agent_id="timing-native", cancel_event=asyncio.Event()
    )
    handler = _model_request_handler(bridge)
    url = "http://127.0.0.1:8765/anthropic/v1/messages/count_tokens"
    sending = asyncio.create_task(handler.send_request(httpx.Request("POST", url, content=Body()), context))
    await entered.wait()
    bridge.begin("current-turn", "claude-haiku-5-5", "low")
    current = trace("current-turn")
    bridge.turn_timing = current
    release.set()
    assert (await sending).status_code == 200
    assert current["counters"] == {"inference_handlers": 0, "count_token_handlers": 0}
    assert current["points_ms"] == []
    if old is not None:
        assert old["counters"] == {"inference_handlers": 0, "count_token_handlers": 0}
        assert old["points_ms"] == []
    assert (
        await handler.send_request(httpx.Request("POST", url, json={"model": bridge.model}), context)
    ).status_code == 200
    assert len(forwarded) == 2
    assert current["counters"] == {"inference_handlers": 0, "count_token_handlers": 1}
    assert len(current["points_ms"]) == 1 and current["points_ms"][0][1] >= 0


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("case", "expected_kind"),
    [
        ("monthly", "budget_exhausted"),
        ("run", "run_budget_exhausted"),
        ("generic", "copilot_error"),
        ("unmarked", "copilot_error"),
        ("unknown_header", "copilot_error"),
        ("opaque_body", "budget_exhausted"),
        ("server_error", "copilot_error"),
        ("child", "copilot_error"),
        ("wrong_session", "copilot_error"),
        ("missing_context", "copilot_error"),
        ("count_tokens", "copilot_error"),
        ("sse", "copilot_error"),
    ],
)
async def test_copilot_budget_refusal_preserves_native_response_and_classifies_only_broker_witness(
    tmp_path, monkeypatch, case, expected_kind
):
    import json

    import httpx
    from copilot import CopilotRequestHandler
    from copilot.copilot_request_handler import _stream_response_to_exchange

    from app.chat.copilot_runtime import _model_request_handler

    code = "run_budget_exhausted" if case == "run" else "budget_exhausted"
    body = json.dumps({"detail": {"code": "rate_limit" if case == "generic" else code}}).encode()
    if case == "opaque_body":
        body = b"Synthetic opaque refusal body"
    elif case == "sse":
        body = b'event: message\ndata: {"type":"message"}\n\n'
    headers = {
        "content-type": "text/event-stream" if case == "sse" else "application/json",
        "content-length": str(len(body)),
        "x-should-retry": "false",
        "x-agnes-budget-refusal": code,
    }
    if case == "unmarked":
        headers.pop("x-should-retry")
    elif case == "generic":
        headers.pop("x-agnes-budget-refusal")
    elif case == "unknown_header":
        headers["x-agnes-budget-refusal"] = "provider_quota"
    reads = []

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            for chunk in (body[:10], body[10:4110], body[4110:]):
                if chunk:
                    reads.append(chunk)
                    yield chunk

    response = httpx.Response(
        200 if case == "sse" else 503 if case == "server_error" else 429, headers=headers, stream=Body()
    )

    async def upstream(self, request, context):
        return response

    monkeypatch.setattr(CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    frames = []
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.native_session_id = "budget-native"
    bridge.begin("budget-turn", "claude-haiku-5-5", "low")
    bridge.observe({"type": "assistant.usage", "data": {"inputTokens": 7, "outputTokens": 2}})
    context = SimpleNamespace(
        parent_agent_id="child" if case == "child" else None,
        session_id="other-native" if case == "wrong_session" else "budget-native",
        cancel_event=asyncio.Event(),
    )
    path = "messages/count_tokens" if case == "count_tokens" else "messages"
    result = await _model_request_handler(bridge).send_request(
        httpx.Request("POST", f"http://127.0.0.1:8765/anthropic/v1/{path}", json={"model": bridge.model}),
        None if case == "missing_context" else context,
    )
    assert result is response
    assert reads == []
    forwarded = []

    async def start_response(status, **kwargs):
        forwarded.append((status, kwargs["headers"]))

    async def write_response(chunk):
        forwarded.append(chunk)

    async def end_response():
        forwarded.append(None)

    await _stream_response_to_exchange(
        result, SimpleNamespace(start_response=start_response, write_response=write_response, end_response=end_response)
    )
    assert forwarded[0] == (response.status_code, {name: [value] for name, value in headers.items()})
    assert b"".join(part for part in forwarded if isinstance(part, bytes)) == body
    assert forwarded[-1] is None
    bridge.observe({"type": "session.error", "data": {"message": "Model request failed with status 429"}})
    bridge.observe({"type": "session.idle", "data": {}})
    bridge.finish()
    error = next(frame for frame in frames if frame["type"] == "error")
    assert error["kind"] == expected_kind
    if expected_kind == "copilot_error":
        assert error["message"] == "Model request failed with status 429"
    else:
        assert "owner can raise" in error["message"]
    facts = next(frame["facts"] for frame in frames if frame["type"] == "run_end")
    assert facts["local_cause"] == (None if expected_kind == "copilot_error" else expected_kind)
    assert facts["is_error"] is True
    assert (bridge.tokens_in, bridge.tokens_out) == (7, 2)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("case", "expected_kind"),
    [
        ("yielded", "task_yielded"),
        ("plain_403", "copilot_error"),
        ("other_refusal", "copilot_error"),
        ("not_403", "copilot_error"),
        ("wrong_session", "copilot_error"),
    ],
)
async def test_copilot_reports_a_yielded_runs_refused_model_call_as_task_yielded(
    tmp_path, monkeypatch, case, expected_kind
):
    import httpx
    from copilot import CopilotRequestHandler

    from app.chat.copilot_runtime import _model_request_handler

    headers = {"content-type": "application/json", "x-agnes-run-refusal": "task_yielded"}
    if case == "plain_403":
        headers.pop("x-agnes-run-refusal")
    elif case == "other_refusal":
        headers["x-agnes-run-refusal"] = "agent_paused"
    response = httpx.Response(401 if case == "not_403" else 403, headers=headers, content=b'{"detail":"x"}')

    async def upstream(self, request, context):
        return response

    monkeypatch.setattr(CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    frames = []
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.native_session_id = "yield-native"
    bridge.begin("yield-turn", "claude-haiku-5-5", "low")
    context = SimpleNamespace(
        parent_agent_id=None,
        session_id="other-native" if case == "wrong_session" else "yield-native",
        cancel_event=asyncio.Event(),
    )
    result = await _model_request_handler(bridge).send_request(
        httpx.Request("POST", "http://127.0.0.1:8765/anthropic/v1/messages", json={"model": bridge.model}), context
    )
    assert result is response
    message = "Authentication failed with provider (HTTP 403)"
    bridge.observe({"type": "session.error", "data": {"message": message}})
    bridge.observe({"type": "session.idle", "data": {}})
    bridge.finish()
    error = next(frame for frame in frames if frame["type"] == "error")
    assert error["kind"] == expected_kind
    assert (error["message"] == message) is (expected_kind == "copilot_error")
    bridge.begin("next-turn", "claude-haiku-5-5", "low")
    assert bridge.run_refusal is None


@pytest.mark.anyio
@pytest.mark.parametrize("action", ["stop", "cancel_context", "turn_switch", "native_switch", "finish"])
async def test_copilot_budget_refusal_does_not_cross_a_stopped_or_replaced_request(tmp_path, monkeypatch, action):
    import httpx
    from copilot import CopilotRequestHandler

    from app.chat.copilot_runtime import _model_request_handler

    entered, release = asyncio.Event(), asyncio.Event()
    body = b'{"detail":{"code":"budget_exhausted"}}'

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield body[:1]
            yield body[1:]

    response = httpx.Response(
        429,
        headers={"x-should-retry": "false", "x-agnes-budget-refusal": "budget_exhausted"},
        stream=Body(),
    )

    async def upstream(self, request, context):
        entered.set()
        await release.wait()
        return response

    monkeypatch.setattr(CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    frames = []
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.native_session_id = "budget-native"
    bridge.begin("budget-turn", "claude-haiku-5-5", "low")
    context = SimpleNamespace(parent_agent_id=None, session_id="budget-native", cancel_event=asyncio.Event())
    sending = asyncio.create_task(
        _model_request_handler(bridge).send_request(
            httpx.Request("POST", "http://127.0.0.1:8765/anthropic/v1/messages", json={"model": bridge.model}),
            context,
        )
    )
    await entered.wait()
    if action == "stop":
        bridge.stop_signal.request_stop()
    elif action == "cancel_context":
        context.cancel_event.set()
    elif action == "turn_switch":
        bridge.begin("next-turn", "claude-haiku-5-5", "low")
    elif action == "native_switch":
        bridge.native_session_id = "next-native"
    elif action == "finish":
        bridge.observe({"type": "session.idle", "data": {}})
    release.set()
    result = await sending
    assert await result.aread() == body

    async def abort():
        bridge.observe({"type": "session.error", "data": {"message": "Request cancelled"}})
        bridge.observe({"type": "session.idle", "data": {}})

    if action == "stop":
        await bridge.stop(SimpleNamespace(abort=abort), "cancel_requested")
    else:
        bridge.observe({"type": "session.error", "data": {"message": "Model request failed with status 429"}})
        bridge.observe({"type": "session.idle", "data": {}})
        if action == "finish":
            from app.chat import copilot_runtime

            async def cancel():
                return SimpleNamespace(cancelled=False)

            monkeypatch.setattr(copilot_runtime, "_MAINTENANCE_CLEANUP_SECONDS", 0.01)
            await bridge.settle_session(
                SimpleNamespace(
                    rpc=SimpleNamespace(history=SimpleNamespace(cancel_background_compaction=cancel)), abort=abort
                )
            )
            await bridge.retire(SimpleNamespace(stop=abort))
    bridge.finish()
    errors = [frame for frame in frames if frame["type"] == "error"]
    assert [frame["kind"] for frame in errors] == ([] if action in {"stop", "finish"} else ["copilot_error"])
    facts = next(frame["facts"] for frame in frames if frame["type"] == "run_end")
    assert facts["local_cause"] == ("cancel_requested" if action == "stop" else None)
    if action == "stop":
        assert next(frame for frame in frames if frame["type"] == "assistant_message")["interrupted_reason"] == (
            "stopped_by_user"
        )


@pytest.mark.anyio
@pytest.mark.parametrize("action", ["next_turn", "stop_after_refusal", "stop_after_error", "stop_before_fast_error"])
async def test_copilot_budget_refusal_resets_each_turn_and_keeps_a_later_user_stop(tmp_path, monkeypatch, action):
    import httpx
    from copilot import CopilotRequestHandler

    from app.chat.copilot_runtime import _model_request_handler

    async def upstream(self, request, context):
        return httpx.Response(
            429,
            headers={"x-should-retry": "false", "x-agnes-budget-refusal": "budget_exhausted"},
            json={"detail": {"code": "budget_exhausted"}},
        )

    monkeypatch.setattr(CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    frames = []
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.native_session_id = "budget-native"
    bridge.begin("budget-turn", "claude-haiku-5-5", "low")
    await _model_request_handler(bridge).send_request(
        httpx.Request("POST", "http://127.0.0.1:8765/anthropic/v1/messages", json={"model": bridge.model}),
        SimpleNamespace(parent_agent_id=None, session_id="budget-native", cancel_event=asyncio.Event()),
    )
    if action == "stop_after_error":
        bridge.observe({"type": "session.error", "data": {"message": "Model request failed with status 429"}})
        assert next(frame for frame in frames if frame["type"] == "error")["kind"] == "budget_exhausted"

    async def abort():
        bridge.observe({"type": "session.error", "data": {"message": "Request cancelled"}})
        bridge.observe({"type": "session.idle", "data": {}})

    if action == "next_turn":
        bridge.begin("next-turn", "claude-haiku-5-5", "low")
        bridge.observe({"type": "session.error", "data": {"message": "Model request failed with status 429"}})
        bridge.observe({"type": "session.idle", "data": {}})
    elif action == "stop_before_fast_error":
        bridge.stop_signal.request_stop()
        bridge.observe({"type": "session.error", "data": {"message": "Model request failed with status 429"}})
        bridge.observe({"type": "session.idle", "data": {}})
        await bridge.stop(SimpleNamespace(abort=abort), "cancel_requested")
    else:
        bridge.stop_signal.request_stop()
        await bridge.stop(SimpleNamespace(abort=abort), "cancel_requested")
    bridge.finish()
    facts = next(frame["facts"] for frame in frames if frame["type"] == "run_end")
    expected_cause = (
        None
        if action == "next_turn"
        else "budget_exhausted"
        if action == "stop_before_fast_error"
        else "cancel_requested"
    )
    assert facts["local_cause"] == expected_cause
    if action == "next_turn":
        assert next(frame for frame in frames if frame["type"] == "error")["kind"] == "copilot_error"
    elif action == "stop_before_fast_error":
        assert facts["is_error"] is True
        assert next(frame for frame in frames if frame["type"] == "error")["kind"] == "budget_exhausted"
        assert "interrupted_reason" not in next(frame for frame in frames if frame["type"] == "assistant_message")
    else:
        assert next(frame for frame in frames if frame["type"] == "assistant_message")["interrupted_reason"] == (
            "stopped_by_user"
        )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("finish_before_ack", "send_unconfirmed"),
    [
        pytest.param(False, False, id="active_at_ack"),
        pytest.param(True, False, id="terminal_before_sdk_ack"),
        pytest.param(False, True, id="acceptance_unconfirmed"),
    ],
)
async def test_copilot_steering_acknowledges_sdk_acceptance_on_the_active_turn(
    tmp_path, finish_before_ack, send_unconfirmed
):
    from types import SimpleNamespace

    frames = []
    sent = []
    accepted = asyncio.Event()
    release = asyncio.Event()

    async def send(text, *, mode):
        sent.append((text, mode))
        accepted.set()
        await release.wait()
        if finish_before_ack:
            bridge.finished.set()
        if send_unconfirmed:
            raise TimeoutError("Steering acceptance is not observable")

    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    session = SimpleNamespace(send=send)
    amendment = {"type": "steer", "turn_id": "turn-1", "client_msg_id": "amend-1", "text": "Use the newer plan"}
    await bridge.steer(session, amendment)
    assert frames[-1] == {
        "type": "steer_result",
        "turn_id": "turn-1",
        "client_msg_id": "amend-1",
        "status": "rejected",
        "reason": "too_late",
    }
    bridge.begin("turn-1", "claude-opus-5-5", "high")
    await bridge.steer(session, {**amendment, "turn_id": "other"})
    assert frames[-1]["reason"] == "too_late"
    assert sent == []
    steering = asyncio.create_task(bridge.steer(session, amendment))
    await accepted.wait()
    assert frames[-1]["status"] == "rejected"
    release.set()
    await steering
    assert sent == [("Use the newer plan", "immediate")]
    expected = {
        "type": "steer_result",
        "turn_id": "turn-1",
        "client_msg_id": "amend-1",
        "status": "unconfirmed" if send_unconfirmed else "delivered",
    }
    if send_unconfirmed:
        expected["reason"] = "delivery_unconfirmed"
    assert frames[-1] == expected
    bridge.finished.set()
    await bridge.steer(session, amendment)
    assert frames[-1]["reason"] == "too_late"
    assert len(sent) == 1


@pytest.mark.anyio
async def test_copilot_follow_up_joins_the_running_answer_when_the_agent_takes_it(tmp_path):
    from types import SimpleNamespace

    from app.chat import runner

    frames = []
    sent = []
    withdrawn = []

    async def send(text, *, mode):
        sent.append((text, mode))
        return f"msg-{len(sent)}"

    async def withdraw_message(request):
        withdrawn.append(request.message_id)
        return SimpleNamespace(removed=True)

    session = SimpleNamespace(send=send, rpc=SimpleNamespace(queue=SimpleNamespace(withdraw_message=withdraw_message)))
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    follow_up = {"type": "user_msg", "turn_id": "turn-2", "text": "and for 2025?", "mergeable": True}
    bridge.begin("turn-1", "claude-opus-5-5", "high")
    assert await bridge.merge_follow_up(session, follow_up) is False
    bridge.mergeable = True
    assert await bridge.merge_follow_up(session, {**follow_up, "mergeable": False}) is False
    bridge.observe({"type": "assistant.message", "data": {"content": "Revenue in 2024 was 10."}})
    assert await bridge.merge_follow_up(session, {**follow_up, runner.MERGE_GROUP: "someone-else@x"}) is False
    assert await bridge.merge_follow_up(session, follow_up) is True
    assert sent == [(runner._merged_prompt(["and for 2025?"], cut_short=True), "immediate")]
    assert "follow_up_taken" not in [frame["type"] for frame in frames]
    bridge.observe({"type": "user.message", "data": {"messageId": "msg-1", "delivery": "queued"}})
    assert "follow_up_taken" not in [frame["type"] for frame in frames]
    bridge.observe({"type": "user.message", "data": {"messageId": "msg-1", "delivery": "steering"}})
    assert frames[-1] == {"type": "follow_up_taken", "turn_ids": ["turn-2"]}
    bridge.observe({"type": "assistant.message", "data": {"content": "2024: 10, 2025: 12"}})
    bridge.terminal = True
    bridge.finished.set()
    bridge.finish()
    answer = next(frame for frame in frames if frame["type"] == "assistant_message")
    assert answer["content"] == "2024: 10, 2025: 12"

    bridge.begin("turn-3", "claude-opus-5-5", "high")
    bridge.mergeable = True
    assert await bridge.merge_follow_up(session, {**follow_up, "turn_id": "turn-4"}) is True
    bridge.terminal = True
    bridge.observe({"type": "user.message", "data": {"messageId": "msg-2", "delivery": "steering"}})
    assert frames[-1]["type"] != "follow_up_taken"
    entry = bridge.follow_ups[0]
    assert await bridge.withdraw_follow_up(session, entry) is True
    assert (withdrawn, entry["state"]) == (["msg-2"], "withdrawn")


@pytest.mark.anyio
async def test_copilot_follow_up_keeps_text_after_an_early_pickup_and_flags_a_failed_send(tmp_path):
    from types import SimpleNamespace

    frames = []

    async def send(text, *, mode):
        return "msg-1"

    async def failing_send(text, *, mode):
        raise RuntimeError("rejected")

    follow_up = {"type": "user_msg", "turn_id": "turn-2", "text": "and for 2025?", "mergeable": True}
    bridge = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.begin("turn-1", "claude-opus-5-5", "high")
    bridge.mergeable = True
    bridge.observe({"type": "assistant.message", "data": {"content": "Revenue in 2024 was 10."}})
    bridge.observe({"type": "user.message", "data": {"messageId": "msg-1", "delivery": "steering"}})
    bridge.observe({"type": "assistant.message", "data": {"content": "2024: 10, 2025: 12"}})
    assert await bridge.merge_follow_up(SimpleNamespace(send=send), follow_up) is True
    bridge.terminal = True
    bridge.finished.set()
    bridge.finish()
    answer = next(frame for frame in frames if frame["type"] == "assistant_message")
    assert answer["content"] == "2024: 10, 2025: 12"

    failing = CopilotBridge(frames.append, tmp_path, None, None, TurnStopSignal(), 3)
    failing.begin("turn-3", "claude-opus-5-5", "high")
    failing.mergeable = True
    assert await failing.merge_follow_up(SimpleNamespace(send=failing_send), follow_up) is True
    assert failing.follow_ups[0]["state"] == "failed"


@pytest.mark.anyio
@pytest.mark.parametrize("exit_kind", ["eof", "canceled_turn", "task_cancel", "invalid_policy"])
async def test_copilot_executor_starts_while_waiting_and_closes_without_a_session(
    tmp_path, monkeypatch, capsys, exit_kind
):
    import json

    import copilot

    from app.chat import copilot_runtime

    started = asyncio.Event()
    waiting = asyncio.Event()
    stopped = asyncio.Event()
    session_calls = []
    forwarded = []

    class Queue(asyncio.Queue):
        async def get(self):
            waiting.set()
            return await super().get()

    class Client:
        def __init__(self, **options):
            pass

        async def __aenter__(self):
            started.set()
            return self

        async def __aexit__(self, *error):
            stopped.set()

        async def list_sessions(self):
            session_calls.append("list")
            raise AssertionError("Session work must wait for an authorized question")

    async def upstream(self, request, context):
        forwarded.append(request)
        raise AssertionError("Startup must not make an inference request")

    monkeypatch.setattr(copilot, "CopilotClient", Client)
    monkeypatch.setattr(copilot.CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setattr(copilot_runtime, "_RUNTIME_PATH", __file__)
    queue = Queue()
    task = asyncio.create_task(copilot_runtime.copilot_agent_loop(queue, tmp_path))
    try:
        async with asyncio.timeout(2):
            await waiting.wait()
        assert started.is_set()
        assert not stopped.is_set()
        assert session_calls == []
        assert forwarded == []
        if exit_kind == "task_cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert stopped.is_set()
            assert capsys.readouterr().out == ""
            return
        await queue.put({"type": "unknown", "model": "invalid"})
        await queue.put({"type": "approval_decision", "request_id": "stale", "decision": "deny"})
        await queue.put({"type": "question_answer", "request_id": "stale", "answers": {}})
        await queue.put({"type": "steer", "turn_id": "stale", "client_msg_id": "early", "text": "Change the plan"})
        if exit_kind in {"canceled_turn", "invalid_policy"}:
            if exit_kind == "canceled_turn":
                await queue.put({"type": "cancel", "turn_id": "canceled"})
            await queue.put(
                {
                    "type": "user_msg",
                    "turn_id": "canceled",
                    "text": "Do not run",
                    "model": "claude-sonnet-5-5" if exit_kind == "canceled_turn" else "invalid",
                    "reasoning_effort": "low" if exit_kind == "canceled_turn" else "invalid",
                }
            )
        await queue.put({"type": "_eof"})
        if exit_kind == "invalid_policy":
            with pytest.raises(ValueError, match="Unsupported Copilot model or reasoning effort"):
                await task
        else:
            await task
        assert stopped.is_set()
        assert session_calls == []
        assert forwarded == []
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    frames = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    expected = [
        {
            "type": "steer_result",
            "turn_id": "stale",
            "client_msg_id": "early",
            "status": "rejected",
            "reason": "too_late",
        }
    ]
    if exit_kind == "canceled_turn":
        assert frames[0] == expected[0]
        assert [frame["type"] for frame in frames] == ["steer_result", "assistant_message", "run_end", "done"]
        assert frames[1] == {
            "type": "assistant_message",
            "content": "",
            "model": "claude-sonnet-5-5",
            "reasoning_effort": "low",
            "interrupted_reason": "stopped_by_user",
        }
        assert (frames[2]["turn_id"], frames[2]["engine"], frames[2]["final"]) == ("canceled", "copilot", True)
        facts = frames[2]["facts"]
        assert (facts["local_cause"], facts["terminal_observed"], facts["num_turns"], facts["is_error"]) == (
            "cancel_requested",
            False,
            0,
            False,
        )
        assert frames[3] == {"type": "done"}
    else:
        assert frames == expected


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case",
    [
        "idle_eof",
        "cancel",
        "cancel_later",
        "eof_blocked",
        "eof_late",
        "pin_change",
        "fraction_reset",
        "second_budget",
        "metadata_unavailable",
        "metadata_malformed",
        "fixed_context",
        "metadata_cancel",
        "metadata_eof",
        "resume_cancel",
        "resume_eof",
        "verification_changed",
        "legacy_large",
        "effort_change",
        "scope_change",
        "unfinished_resume",
        "fixed_format",
        "automatic",
        "fast",
        "fast_resume",
    ],
)
async def test_copilot_prepares_idle_without_a_question_and_revalidates_dispatch(tmp_path, monkeypatch, capsys, case):

    import threading

    import copilot

    from app.chat import copilot_runtime

    loop_thread = threading.get_ident()
    read_context = copilot_runtime._read_context

    def threaded_context(*args, **kwargs):
        assert threading.get_ident() != loop_thread
        return read_context(*args, **kwargs)

    monkeypatch.setattr(copilot_runtime, "_read_context", threaded_context)

    created = asyncio.Event()
    release = asyncio.Event()
    stopped = asyncio.Event()
    closed = []
    opened = []
    sent = []
    model_updates = []
    metadata_entered = asyncio.Event()
    metadata_release = asyncio.Event()
    reopen_entered = asyncio.Event()
    control_read = asyncio.Event()
    metadata_calls = []
    emitted = []

    if case == "cancel_later":
        from app.chat import runner

        def capture(frame):
            emitted.append(frame)
            if frame.get("type") == "run_end" and frame.get("turn_id") == "question-2":
                queue.put_nowait({"type": "_eof"})

        monkeypatch.setattr(runner, "_emit", capture)

    class Queue(asyncio.Queue):
        async def get(self):
            frame = await super().get()
            if frame.get("type") in {"cancel", "_eof"}:
                control_read.set()
            return frame

    queue = Queue()
    identity = "agnes-" + copilot_runtime.hashlib.sha256(str(tmp_path).encode()).hexdigest()[:32]
    persisted = {identity} if case in {"unfinished_resume", "legacy_large", "fast_resume"} else set()
    (tmp_path / "CLAUDE.md").write_text("Initial authorized instructions")

    class Session:
        def __init__(self, options):
            self.options = options
            self.model = options["model"]
            self.rpc = SimpleNamespace(metadata=SimpleNamespace(context_info=self.context_info))

        async def context_info(self, params, *, timeout):
            assert params.output_token_limit == params.prompt_token_limit == 0
            assert timeout > 0
            metadata_calls.append((self, params.selected_model))
            metadata_entered.set()
            if case in {"metadata_cancel", "metadata_eof"}:
                await metadata_release.wait()
            if case == "metadata_unavailable":
                return SimpleNamespace(context_info=None)
            budget = (
                160_000 if case == "second_budget" or case == "verification_changed" and len(opened) > 1 else 128_000
            )
            fixed = 64_001 if case == "fixed_context" else 503
            conversation = 84_088 if case == "legacy_large" else 1_000
            fraction = self.options["infinite_sessions"].get("background_compaction_threshold", 0.8)
            return SimpleNamespace(
                context_info=SimpleNamespace(
                    model_name=params.selected_model or self.model,
                    prompt_token_limit=False if case == "metadata_malformed" else budget,
                    limit=budget,
                    buffer_tokens=budget // 20,
                    compaction_threshold=int(fraction * budget),
                    system_tokens=fixed,
                    tool_definitions_tokens=0,
                    conversation_tokens=conversation,
                    total_tokens=fixed + conversation,
                )
            )

        async def set_model(self, model, **options):
            model_updates.append((model, options))
            self.model = model

        async def disconnect(self):
            closed.append(self)

        async def send(self, text):
            persisted.add(identity)
            controllers = [tool for tool in self.options["tools"] if tool.name == "request_model_tier"]
            assert len(controllers) == (1 if case == "automatic" else 0)
            if controllers:
                assert controllers[0].defer == "never"
                assert "custom:request_model_tier" in self.options["available_tools"]
            sent.append((text, self.model, self.options["system_message"]["content"], self.options))
            self.options["on_event"]({"type": "assistant.message_delta", "data": {"deltaContent": "Authorized answer"}})
            self.options["on_event"]({"type": "assistant.message", "data": {"content": "Authorized answer"}})
            self.options["on_event"]({"type": "session.idle", "data": {}})
            if case != "cancel_later":
                await queue.put({"type": "_eof"})

    class Client:
        def __init__(self, **options):
            self.options = options

        async def __aenter__(self):
            return self

        async def __aexit__(self, *error):
            stopped.set()

        async def list_sessions(self):
            return [SimpleNamespace(session_id=session_id) for session_id in persisted]

        async def create_session(self, **options):
            if options.get("name"):
                persisted.add(options["session_id"])
            opened.append(("create", options))
            options["on_event"](
                {"type": "session.mcp_server_tools_loaded", "data": {"serverName": "agnes", "toolCount": 12}}
            )
            options["on_event"](
                {
                    "type": "session.mcp_server_status_changed",
                    "data": {"serverName": "agnes", "status": "connected", "error": "PRIVATE_MCP_ERROR"},
                }
            )
            options["on_event"](
                {
                    "type": "session.mcp_server_tools_loaded",
                    "data": {"serverName": "PRIVATE_SERVER", "toolCount": 13},
                }
            )
            created.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                if case != "eof_late":
                    raise
            return Session(options)

        async def resume_session(self, session_id, *, continue_pending_work, **options):
            assert continue_pending_work is True
            if session_id not in persisted:
                raise RuntimeError("Failed to load session events: Session not found: " + session_id)
            opened.append(("resume", options))
            created.set()
            await release.wait()
            if case in {"resume_cancel", "resume_eof"}:
                reopen_entered.set()
                await metadata_release.wait()
            return Session(options)

    monkeypatch.delenv("AGNES_SESSION_ID", raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:1/anthropic")
    monkeypatch.setattr(copilot, "CopilotClient", Client)
    monkeypatch.setattr(copilot_runtime, "_RUNTIME_PATH", __file__)
    prepare = {
        "type": "copilot_prepare",
        "model": "claude-sonnet-5-5",
        "reasoning_effort": "low",
        "copilot_context": "scope-1",
    }
    if case in {
        "automatic",
        "fraction_reset",
        "effort_change",
        "second_budget",
        "metadata_unavailable",
        "metadata_malformed",
        "fixed_context",
        "metadata_cancel",
        "metadata_eof",
        "verification_changed",
        "legacy_large",
        "resume_cancel",
        "resume_eof",
        "fast",
        "fast_resume",
    }:
        prepare["model"] = "claude-haiku-5-5"
    if case == "automatic":
        prepare["copilot_routing"] = {"max_changes": 8}
    if case in {"fast", "fast_resume"}:
        prepare["copilot_fast_conversation"] = True
    await queue.put(prepare)
    diagnostics = {"runner_origin_ns": copilot_runtime.time.monotonic_ns(), "runner_pid": 42, "runner_ready_ms": 9}
    task = asyncio.create_task(
        copilot_runtime.copilot_agent_loop(
            queue, tmp_path, diagnostics=diagnostics, fast_conversation=case in {"fast", "fast_resume"}
        )
    )
    prepared = asyncio.create_task(created.wait())
    try:
        completed, _ = await asyncio.wait({task, prepared}, return_when=asyncio.FIRST_COMPLETED)
        if task in completed:
            await task
        assert created.is_set()
        assert sent == []
        assert stopped.is_set() is False
        first = opened[0][1]
        assert not {"max_output_tokens", "max_context_window_tokens"} & first["provider"].keys()
        assert first["provider"]["max_prompt_tokens"] == context_window(first["model"])
        assert first["infinite_sessions"] == {"enabled": True, "background_compaction_threshold": 0.8}
        denied = await first["hooks"]["on_pre_tool_use"]({"toolName": "bash", "toolArgs": {"command": "forbidden"}}, {})
        assert denied["permissionDecision"] == "deny"
        assert "on_user_input_request" not in first and "builtin:ask_user" not in first["available_tools"]
        ask = next(tool for tool in first["tools"] if tool.name == "ask_user")
        premature = await ask.handler(SimpleNamespace(arguments={"questions": []}))
        assert premature.result_type == "denied" and premature.text_result_for_llm == "Turn is not active"
        if case in {"metadata_cancel", "metadata_eof", "resume_cancel", "resume_eof"}:
            release.set()
            async with asyncio.timeout(2):
                await (reopen_entered if case.startswith("resume_") else metadata_entered).wait()
            await queue.put({**prepare, "type": "user_msg", "turn_id": "question-1", "text": "Never send"})
            await queue.put({"type": "cancel" if case.endswith("_cancel") else "_eof", "turn_id": "question-1"})
            async with asyncio.timeout(2):
                await control_read.wait()
            if case.endswith("_cancel"):
                metadata_release.set()
                await queue.put({"type": "_eof"})
            async with asyncio.timeout(2):
                await task
        elif case in {"eof_blocked", "eof_late"}:
            await queue.put({"type": "_eof"})
            async with asyncio.timeout(2):
                await task
        else:
            question = {**prepare, "type": "user_msg", "turn_id": "question-1", "text": "One authorized question"}
            if case == "cancel":
                await queue.put(question)
                await queue.put({"type": "cancel", "turn_id": "question-1"})
            elif case == "cancel_later":
                await queue.put(question)
                await queue.put({**question, "turn_id": "question-2", "text": "Never send the cancelled follow-up"})
                await queue.put({"type": "cancel", "turn_id": "question-2"})
                async with asyncio.timeout(2):
                    await control_read.wait()
                assert not any(frame["type"] in {"assistant_message", "run_end", "done"} for frame in emitted)
            elif case == "pin_change":
                await queue.put({**question, "model": "claude-haiku-5-5"})
            elif case == "fraction_reset":
                await queue.put({**question, "model": "claude-opus-5-5"})
            elif case == "effort_change":
                await queue.put({**question, "reasoning_effort": "high"})
            elif case in {
                "automatic",
                "second_budget",
                "metadata_unavailable",
                "metadata_malformed",
                "fixed_context",
                "verification_changed",
                "legacy_large",
                "fast",
                "fast_resume",
            }:
                await queue.put(question)
            elif case == "scope_change":
                (tmp_path / "CLAUDE.md").write_text("Current narrowed instructions")
                await queue.put({**question, "copilot_context": "scope-2"})
            elif case == "fixed_format":
                await queue.put(
                    {**question, "text": 'Return only JSON: {"ready":true}', "response_format": {"type": "json_object"}}
                )
            release.set()
            if case in {"idle_eof", "cancel", "unfinished_resume"}:
                await queue.put({"type": "_eof"})
            if case == "verification_changed":
                async with asyncio.timeout(2):
                    with pytest.raises(RuntimeError, match="context policy"):
                        await task
            else:
                async with asyncio.timeout(2):
                    await task
        assert stopped.is_set()
        if case in {
            "idle_eof",
            "cancel",
            "eof_blocked",
            "eof_late",
            "unfinished_resume",
            "metadata_cancel",
            "metadata_eof",
            "resume_cancel",
            "resume_eof",
            "verification_changed",
        }:
            assert sent == []
        else:
            assert len(sent) == 1
            assert sent[0][0] == (
                'Return only JSON: {"ready":true}' if case == "fixed_format" else "One authorized question"
            )
            expected_model = (
                "claude-opus-5-5"
                if case == "fraction_reset"
                else "claude-haiku-5-5"
                if case
                in {
                    "pin_change",
                    "automatic",
                    "effort_change",
                    "second_budget",
                    "metadata_unavailable",
                    "metadata_malformed",
                    "fixed_context",
                    "legacy_large",
                    "fast",
                    "fast_resume",
                }
                else "claude-sonnet-5-5"
            )
            assert sent[0][1] == expected_model
            assert not {"max_output_tokens", "max_context_window_tokens"} & sent[0][3]["provider"].keys()
            assert sent[0][3]["provider"]["max_prompt_tokens"] == context_window(expected_model)
            expected_fraction = (
                0.4
                if case == "second_budget"
                else 0.5
                if case in {"pin_change", "automatic", "effort_change", "legacy_large", "fast", "fast_resume"}
                else 0.8
            )
            assert sent[0][3]["infinite_sessions"]["background_compaction_threshold"] == expected_fraction
            assert len(opened) <= (3 if case == "fraction_reset" else 2)
        if case in {"pin_change", "fraction_reset"}:
            assert [kind for kind, _ in opened] == (
                ["create", "resume", "resume"] if case == "fraction_reset" else ["create", "resume"]
            )
            assert model_updates == []
        if case == "effort_change":
            assert [kind for kind, _ in opened] == ["create", "resume"]
            assert model_updates == [
                (
                    "claude-haiku-5-5",
                    {"reasoning_effort": "high", "model_capabilities": capabilities("claude-haiku-5-5", "anthropic")},
                )
            ]
        if case == "legacy_large":
            assert [kind for kind, _ in opened] == ["resume", "resume"]
        if case in {"metadata_unavailable", "metadata_malformed", "fixed_context"}:
            assert [kind for kind, _ in opened] == ["create"]
        if case == "verification_changed":
            assert [kind for kind, _ in opened] == ["create", "resume"]
        for _, options in opened:
            assert not {"max_output_tokens", "max_context_window_tokens"} & options["provider"].keys()
            assert options["provider"]["max_prompt_tokens"] == context_window(options["model"])
        if case == "scope_change":
            assert [kind for kind, _ in opened] == ["create", "resume"]
            assert "Current narrowed instructions" in sent[0][2]
            assert "Initial authorized instructions" not in sent[0][2]
        if case != "eof_blocked":
            assert closed
        if case == "cancel_later":
            ended = [frame for frame in emitted if frame["type"] == "run_end"]
            assert [frame["turn_id"] for frame in ended] == ["question-1", "question-2"]
            assert [frame["facts"]["local_cause"] for frame in ended] == [None, "cancel_requested"]
            assert [frame["content"] for frame in emitted if frame["type"] == "assistant_message"] == [
                "Authorized answer",
                "",
            ]
        elif case == "cancel":
            import json

            frames = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
            assert [frame.get("interrupted_reason") for frame in frames if frame["type"] == "assistant_message"] == [
                "stopped_by_user"
            ]
            ended = [frame for frame in frames if frame["type"] == "run_end"]
            assert len(ended) == 1
            assert ended[0]["facts"]["terminal_observed"] is False
            assert ended[0]["facts"]["num_turns"] == 0
        elif case in {"fast", "fast_resume"}:
            import json

            captured = capsys.readouterr()
            frames = [json.loads(line) for line in captured.out.splitlines()]
            traces = [json.loads(line.removeprefix("chat_timing_v1 ")) for line in captured.err.splitlines()]
            assert len(traces) == 1
            trace = traces[0]
            assert trace["kind"] == "copilot_turn" and trace["turn_id"] == "question-1"
            assert 1 <= len(trace["points_ms"]) <= 32
            assert [at for _, at in trace["points_ms"]] == sorted(at for _, at in trace["points_ms"])
            assert all(at >= 0 for _, at in trace["points_ms"])
            assert trace["counters"] == {"inference_handlers": 0, "count_token_handlers": 0}
            assert "One authorized question" not in captured.err and "PRIVATE_" not in captured.err
            assert [frame["type"] for frame in frames][-1] == "done"
            assert not any(frame.get("type") == "chat_timing_v1" for frame in frames)
        elif case == "automatic":
            import json

            frames = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
            ended = next(frame for frame in frames if frame["type"] == "run_end")
            measured = ended["facts"]["copilot_diagnostics"]
            assert {key: measured[key] for key in diagnostics} == diagnostics
            assert measured["mcp_agnes_tools_count"] == 12
            assert measured["session_resumed"] == 0
            assert {
                "native_loop_started_ms",
                "sdk_start_ms",
                "session_list_ms",
                "session_options_ms",
                "session_open_started_ms",
                "session_open_ms",
                "mcp_agnes_tools_loaded_ms",
                "mcp_agnes_connected_ms",
            } <= measured.keys()
            assert "PRIVATE_" not in json.dumps(measured)
            assert not any("copilot_diagnostics" in frame for frame in frames if frame["type"] != "run_end")
    finally:
        release.set()
        metadata_release.set()
        if not prepared.done():
            prepared.cancel()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, prepared, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.parametrize("control", ["cancel", "_eof"])
async def test_copilot_warm_live_revalidation_consumes_control_before_second_send(tmp_path, monkeypatch, control):
    import copilot

    from app.chat import copilot_runtime, runner

    queue = asyncio.Queue()
    first_done = asyncio.Event()
    metadata_entered = asyncio.Event()
    release_metadata = asyncio.Event()
    frames = []
    sent = []
    opened = []
    closed = []
    stopped = []
    identity = "agnes-" + copilot_runtime.hashlib.sha256(str(tmp_path).encode()).hexdigest()[:32]
    policy = {"model": "claude-haiku-5-5", "reasoning_effort": "low"}

    def emit(frame):
        frames.append(frame)
        if frame["type"] == "done":
            first_done.set()

    class Session:
        def __init__(self, options):
            self.options = options
            self.rpc = SimpleNamespace(metadata=SimpleNamespace(context_info=self.context_info))

        async def context_info(self, params, *, timeout):
            if first_done.is_set() and not metadata_entered.is_set():
                metadata_entered.set()
                await release_metadata.wait()
            return SimpleNamespace(
                context_info=SimpleNamespace(
                    model_name=params.selected_model,
                    prompt_token_limit=128_000,
                    limit=128_000,
                    buffer_tokens=6_400,
                    compaction_threshold=int(
                        self.options["infinite_sessions"]["background_compaction_threshold"] * 128_000
                    ),
                    system_tokens=503,
                    tool_definitions_tokens=0,
                    conversation_tokens=1_000,
                    total_tokens=1_503,
                )
            )

        async def set_model(self, model, **options):
            assert model == policy["model"]
            assert options == {"reasoning_effort": "high"}

        async def send(self, text):
            sent.append(text)
            self.options["on_event"]({"type": "assistant.message", "data": {"content": "Answer " + text}})
            self.options["on_event"]({"type": "session.idle", "data": {}})

        async def disconnect(self):
            closed.append(self)

    class Client:
        def __init__(self, **options):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *error):
            stopped.append(True)

        async def list_sessions(self):
            return [SimpleNamespace(session_id=identity)] if opened else []

        async def create_session(self, **options):
            value = Session(options)
            opened.append(value)
            return value

        async def resume_session(self, session_id, *, continue_pending_work, **options):
            assert session_id == identity
            assert continue_pending_work is True
            value = Session(options)
            opened.append(value)
            return value

    monkeypatch.delenv("AGNES_SESSION_ID", raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:1/anthropic")
    monkeypatch.setattr(copilot, "CopilotClient", Client)
    monkeypatch.setattr(copilot_runtime, "_RUNTIME_PATH", __file__)
    monkeypatch.setattr(runner, "_emit", emit)
    await queue.put({"type": "user_msg", "turn_id": "one", "text": "one", **policy})
    task = asyncio.create_task(copilot_runtime.copilot_agent_loop(queue, tmp_path))
    try:
        async with asyncio.timeout(2):
            await first_done.wait()
        assert sent == ["one"]
        assert queue.empty()
        await queue.put({"type": "user_msg", "turn_id": "two", "text": "two", **policy, "reasoning_effort": "high"})
        async with asyncio.timeout(2):
            await metadata_entered.wait()
        await queue.put({"type": control, "turn_id": "two"})
        release_metadata.set()
        if control == "cancel":
            await queue.put({"type": "_eof"})
        async with asyncio.timeout(2):
            await task
        assert sent == ["one"]
        ended = [frame for frame in frames if frame["type"] == "run_end"]
        assert [frame["turn_id"] for frame in ended] == (["one", "two"] if control == "cancel" else ["one"])
        if control == "cancel":
            assert ended[-1]["facts"]["local_cause"] == "cancel_requested"
            assert ended[-1]["facts"]["terminal_observed"] is False
            assert ended[-1]["facts"]["num_turns"] == 0
            assert [frame.get("interrupted_reason") for frame in frames if frame["type"] == "assistant_message"] == [
                None,
                "stopped_by_user",
            ]
        assert stopped == [True]
        assert sorted(map(id, closed)) == sorted(map(id, opened))
    finally:
        release_metadata.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "control",
    [
        "unknown",
        "_eof",
        "cancel",
        "external_cancel",
        "deadline",
        "forced_restart",
        "cleanup_failure",
        "abort_without_idle",
    ],
)
async def test_copilot_maintenance_barrier_keeps_next_question_queued_and_handles_shutdown(
    tmp_path, monkeypatch, control
):
    import copilot

    from app.chat import copilot_runtime, runner

    held = asyncio.Event()
    read_control = asyncio.Event()
    cancel_entered = asyncio.Event()
    release_cancel = asyncio.Event()
    retirement_entered = asyncio.Event()
    release_retirement = asyncio.Event()
    frames = []
    sent = []
    disconnected = []
    sessions = []
    epochs = []
    forced = []
    retiring = control in {"deadline", "forced_restart", "cleanup_failure"}
    policy = {"model": "claude-haiku-5-5", "reasoning_effort": "low"}

    class Queue(asyncio.Queue):
        async def get(self):
            frame = await super().get()
            if frame["type"] == control:
                read_control.set()
            return frame

    queue = Queue()

    class Session:
        def __init__(self, options):
            self.observe = options["on_event"]
            self.rpc = SimpleNamespace(history=SimpleNamespace(cancel_background_compaction=self.cancel))

        async def send(self, text):
            sent.append(text)
            self.observe({"type": "assistant.message", "data": {"content": "Answer " + text}})
            if text == "one":
                self.observe({"type": "session.compaction_start", "data": {"compactionAttemptId": "held"}})
            if control != "abort_without_idle" or text != "one":
                self.observe({"type": "session.idle", "data": {}})
            if text == "one":
                held.set()
            else:
                await queue.put({"type": "_eof"})

        async def cancel(self):
            cancel_entered.set()
            await release_cancel.wait()
            return SimpleNamespace(cancelled=not retiring)

        async def abort(self):
            if control == "abort_without_idle":
                raise RuntimeError("Abort failed before root idle")

        async def disconnect(self):
            disconnected.append(True)

    class Client:
        def __init__(self, **options):
            epochs.append(self)

        async def stop(self):
            retirement_entered.set()
            await release_retirement.wait()
            await sessions[-1].disconnect()
            if control in {"forced_restart", "cleanup_failure"}:
                raise RuntimeError("Graceful cleanup failed")

        async def force_stop(self):
            forced.append(True)
            if control == "cleanup_failure":
                raise RuntimeError("Forced cleanup failed")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *error):
            pass

        async def list_sessions(self):
            return []

        async def create_session(self, **options):
            session = Session(options)
            sessions.append(session)
            return session

    monkeypatch.setattr(copilot, "CopilotClient", Client)
    monkeypatch.setattr(copilot_runtime, "_RUNTIME_PATH", __file__)
    monkeypatch.setattr(copilot_runtime, "_MAINTENANCE_CLEANUP_SECONDS", 0.1)
    if retiring:
        monkeypatch.setattr(copilot_runtime, "_MAINTENANCE_DRAIN_SECONDS", 0)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:1/anthropic")
    monkeypatch.setattr(runner, "_emit", frames.append)
    await queue.put({"type": "user_msg", "turn_id": "one", "text": "one", **policy})
    task = asyncio.create_task(copilot_runtime.copilot_agent_loop(queue, tmp_path))
    try:
        async with asyncio.timeout(3):
            await held.wait()
            await queue.put({"type": "user_msg", "turn_id": "two", "text": "two", **policy})
            if control == "external_cancel":
                task.cancel()
            elif not retiring:
                await queue.put({"type": "cancel" if control == "abort_without_idle" else control, "turn_id": "one"})
            if control == "unknown":
                await read_control.wait()
            else:
                await cancel_entered.wait()
            assert sent == ["one"]
            assert not any(frame["type"] in {"assistant_message", "run_end", "done"} for frame in frames)
            assert disconnected == []
            if control == "unknown":
                sessions[0].observe(
                    {"type": "session.compaction_complete", "data": {"compactionAttemptId": "held", "success": True}}
                )
            release_cancel.set()
            if control != "unknown":
                await retirement_entered.wait()
                assert not any(frame["type"] in {"assistant_message", "run_end", "done"} for frame in frames)
                assert sent == ["one"]
            release_retirement.set()
            result = (await asyncio.gather(task, return_exceptions=True))[0]
    finally:
        release_cancel.set()
        release_retirement.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    if control == "cleanup_failure":
        assert isinstance(result, RuntimeError)
        assert str(result) == "Copilot executor cleanup could not be confirmed"
        assert sent == ["one"]
        assert len(epochs) == 1
        assert not any(frame["type"] in {"assistant_message", "run_end", "done", "error"} for frame in frames)
        assert forced == [True]
        return
    if control == "abort_without_idle":
        assert isinstance(result, RuntimeError)
        assert str(result) == "Copilot turn did not reach a settled final boundary"
        assert sent == ["one"]
        assert len(epochs) == 1
        assert not any(frame["type"] in {"assistant_message", "run_end", "done", "error"} for frame in frames)
        return
    assert isinstance(result, asyncio.CancelledError) if control == "external_cancel" else result is None
    assert sent == (["one", "two"] if control in {"unknown", "cancel"} or retiring else ["one"])
    endings = [frame for frame in frames if frame["type"] == "run_end"]
    assert len(endings) == len(sent)
    assert endings[0]["facts"]["is_error"] is False
    assert endings[0]["facts"]["background_tasks_pending"] == 0
    if control == "cancel":
        assert endings[0]["facts"]["local_cause"] == "cancel_requested"
    elif control == "_eof":
        assert endings[0]["facts"]["local_cause"] is None
        assert "interrupted_reason" not in next(frame for frame in frames if frame["type"] == "assistant_message")
    assert len(epochs) == (2 if retiring or control == "cancel" else 1)
    assert disconnected == [True] * (2 if retiring or control == "cancel" else 1)
    assert forced == ([True] if control == "forced_restart" else [])


@pytest.mark.anyio
@pytest.mark.parametrize("control", ["_eof", "unknown"])
async def test_copilot_active_control_frames_do_not_become_hidden_questions(tmp_path, monkeypatch, control):
    import copilot

    from app.chat import copilot_runtime, runner

    read_control = asyncio.Event()
    sent = []
    frames = []
    background = []

    class Queue(asyncio.Queue):
        async def get(self):
            frame = await super().get()
            if frame["type"] == control:
                read_control.set()
            return frame

    queue = Queue()
    policy = {"model": "claude-sonnet-5-5", "reasoning_effort": "low"}

    class Session:
        def __init__(self, options):
            self.options = options

        def finish(self, text):
            self.options["on_event"]({"type": "assistant.message", "data": {"content": "Answer " + text}})
            self.options["on_event"]({"type": "session.idle", "data": {}})

        async def send(self, text):
            sent.append(text)
            if text == "one":
                await queue.put({"type": control, "text": "hidden", **policy})
                if control == "unknown":
                    for value in ["two", "three"]:
                        await queue.put({"type": "user_msg", "turn_id": value, "text": value, **policy})

                async def finish_after_control():
                    await read_control.wait()
                    self.finish(text)

                background.append(asyncio.create_task(finish_after_control()))
            else:
                self.finish(text)
                if text == "three" or text == "hidden":
                    await queue.put({"type": "_eof"})

        async def disconnect(self):
            pass

    class Client:
        def __init__(self, **options):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *error):
            pass

        async def list_sessions(self):
            return []

        async def create_session(self, **options):
            return Session(options)

    monkeypatch.setattr(copilot, "CopilotClient", Client)
    monkeypatch.setattr(copilot_runtime, "_RUNTIME_PATH", __file__)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:1/anthropic")
    monkeypatch.setattr(runner, "_emit", frames.append)
    await queue.put({"type": "user_msg", "turn_id": "one", "text": "one", **policy})
    try:
        async with asyncio.timeout(3):
            await copilot_runtime.copilot_agent_loop(queue, tmp_path)
    finally:
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)
    expected = ["one"] if control == "_eof" else ["one", "two", "three"]
    assert sent == expected
    assert [frame["content"] for frame in frames if frame["type"] == "assistant_message"] == [
        "Answer " + text for text in expected
    ]
    assert len([frame for frame in frames if frame["type"] == "done"]) == len(expected)


@pytest.mark.anyio
async def test_copilot_control_changes_next_round_without_rewriting_history_and_stop_wins(tmp_path, monkeypatch):
    import json

    import httpx
    from copilot import CopilotRequestHandler

    from app.chat.copilot_runtime import _model_request_handler

    forwarded = []

    async def upstream(self, request, context):
        forwarded.append((json.loads(await request.aread()), dict(request.headers)))
        return httpx.Response(200, json={"type": "message"})

    monkeypatch.setattr(CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    bridge = CopilotBridge(lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.native_session_id = "native-routing"
    bridge.begin("auto-turn", "claude-haiku-5-5", "low", routing={"max_changes": 3})
    handler = _model_request_handler(bridge)
    context = SimpleNamespace(parent_agent_id=None, session_id="native-routing")
    body = {
        "model": "claude-haiku-5-5",
        "thinking": {"type": "adaptive"},
        "messages": [{"role": "assistant", "content": [{"type": "thinking", "thinking": "opaque", "signature": "s"}]}],
        "tools": [{"name": "fixture"}],
    }

    async def send(path="messages", model=None):
        return await handler.send_request(
            httpx.Request(
                "POST", f"http://127.0.0.1:8765/anthropic/v1/{path}", json={**body, "model": model or body["model"]}
            ),
            context,
        )

    def choice(ident, tier, reason="reasoning", agent_id=None):
        return SimpleNamespace(
            tool_call_id=ident,
            agent_id=agent_id,
            session_id="native-routing",
            arguments={"tier": tier, "reason": reason},
        )

    assert (await send()).status_code == 200
    assert (await bridge.request_model_tier(choice("child", "heavy", agent_id="child"))).result_type == "denied"
    accepted = await asyncio.gather(
        bridge.request_model_tier(choice("heavy", "heavy")),
        bridge.request_model_tier(choice("light-same-round", "light", "routine")),
    )
    assert all(result.result_type == "success" for result in accepted)
    assert (await send("messages/count_tokens")).status_code == 200
    assert (await send()).status_code == 200
    assert (await bridge.request_model_tier(choice("light-next-round", "light", "routine"))).result_type == "success"
    assert (await send()).status_code == 200
    inference = [(payload, headers) for payload, headers in forwarded if "x-agnes-copilot-tier" in headers]
    assert [headers["x-agnes-copilot-tier"] for _, headers in inference] == ["light", "heavy", "light"]
    assert all(payload == body for payload, _ in inference)
    assert bridge.model_calls == 3
    assert (await bridge.request_model_tier(choice("too-many", "heavy"))).result_type == "denied"
    bridge.stop_signal.request_stop()
    assert (await bridge.request_model_tier(choice("stopped", "standard"))).result_type == "denied"
    assert (await send()).status_code == 403
    assert len(forwarded) == 4
    bridge.begin("pinned", "claude-opus-5-5", "high")
    assert (await bridge.request_model_tier(choice("pin", "light"))).result_type == "denied"
    assert (await send(model="claude-haiku-5-5")).status_code == 403


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case",
    ["root", "child", "subagent", "subagent_unoffered", "other_session", "other_agent", "stopped", "adaptive_override"],
)
async def test_copilot_fast_role_checks_native_identity_without_inline_routing(tmp_path, monkeypatch, case):
    import httpx
    from copilot import CopilotRequestHandler

    from app.chat.copilot_runtime import _model_request_handler, _policy, _session_options

    forwarded = []

    async def upstream(self, request, context):
        forwarded.append((request.url.path, await request.aread(), dict(request.headers)))
        return httpx.Response(200, json={"type": "message"})

    monkeypatch.setattr(CopilotRequestHandler, "send_request", upstream)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    bridge = CopilotBridge(lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3, fast_conversation=True)
    bridge.native_session_id = "native-fast"
    bridge.begin("fast-turn", "claude-haiku-5-5", "low")
    frame = {"model": bridge.model, "reasoning_effort": bridge.effort, "copilot_fast_conversation": True}
    assert _policy(frame, fast_conversation=True) == ("claude-haiku-5-5", "low")
    for changed in (
        {"model": "claude-opus-5-5"},
        {"reasoning_effort": "high"},
        {"copilot_fast_conversation": False},
        {"copilot_routing": {"max_changes": 8}},
    ):
        with pytest.raises(ValueError, match="fixed"):
            _policy({**frame, **changed}, fast_conversation=True)
    with pytest.raises(ValueError, match="fixed"):
        _policy(frame)
    options, _ = _session_options(
        bridge, tmp_path, (bridge.model, bridge.effort), include_restore=False, context="fast"
    )
    assert "custom:request_model_tier" not in options["available_tools"]
    assert "request_model_tier" not in {tool.name for tool in options["tools"]}
    assert {"EnterPlanMode", "ExitPlanMode"} <= {tool.name for tool in options["tools"]}
    with pytest.raises(ValueError, match="fixed"):
        bridge.begin("mutation", "claude-opus-5-5", "high")
    subagent = case.startswith("subagent")
    assert bridge.subagent_types == {"general-purpose", "explore"}
    if case == "subagent_unoffered":
        bridge.subagent_types = frozenset()
    context = SimpleNamespace(
        session_id="other-native" if case == "other_session" else "native-fast",
        agent_id="other-agent" if case == "other_agent" else "sub-1" if subagent else "native-fast",
        parent_agent_id="parent" if case == "child" else "native-fast" if subagent else None,
        cancel_event=asyncio.Event(),
    )
    if case == "stopped":
        bridge.stop_signal.request_stop()
    body = {
        "model": bridge.model,
        "thinking": {"type": "disabled" if case == "adaptive_override" else "adaptive"},
        "output_config": {"effort": "low"},
        "messages": [{"role": "user", "content": "question"}],
    }
    handler = _model_request_handler(bridge)
    response = await handler.send_request(
        httpx.Request("POST", "http://127.0.0.1:8765/anthropic/v1/messages", json=body), context
    )
    assert response.status_code == (200 if case in {"root", "subagent"} else 403)
    assert len(forwarded) == int(case in {"root", "subagent"})
    if case == "subagent":
        context.agent_id = "native-fast"
        assert (
            await handler.send_request(
                httpx.Request("POST", "http://127.0.0.1:8765/anthropic/v1/messages", json=body), context
            )
        ).status_code == 403
        assert len(forwarded) == 1
    if case == "root":
        import json

        assert json.loads(forwarded[0][1]) == body
        assert "x-agnes-copilot-tier" not in forwarded[0][2]
        count = httpx.Request(
            "POST",
            "http://127.0.0.1:8765/anthropic/v1/messages/count_tokens",
            json={"model": bridge.model, "messages": body["messages"]},
        )
        context.agent_id = "other-agent"
        assert (await handler.send_request(count, context)).status_code == 403
        assert len(forwarded) == 1


@pytest.mark.anyio
async def test_copilot_view_image_shows_workspace_images_only(tmp_path, monkeypatch):
    import base64
    import io

    from PIL import Image

    from app.chat.copilot_view_image import harness_text

    monkeypatch.setenv("AGNES_ACTION_MODE", "0")
    workdir = tmp_path / "work"
    (workdir / "uploads").mkdir(parents=True)
    buffer = io.BytesIO()
    Image.new("RGB", (40, 20), (200, 30, 30)).save(buffer, format="PNG")
    (workdir / "uploads" / "shot.png").write_bytes(buffer.getvalue())
    Image.new("RGB", (3000, 1500), (10, 200, 10)).save(workdir / "uploads" / "big.png", format="PNG")
    (workdir / "uploads" / "notes.txt").write_text("not an image")
    (workdir / "uploads" / "broken.png").write_bytes(buffer.getvalue()[:-30])
    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new("RGB", (3000, 1000), (10, 10, 200)).save(workdir / "uploads" / "rotated.jpg", format="JPEG", exif=exif)
    (tmp_path / "secret.png").write_bytes(buffer.getvalue())
    (workdir / "uploads" / "link.png").symlink_to(tmp_path / "secret.png")
    bridge = CopilotBridge(lambda frame: None, workdir, None, None, TurnStopSignal(), 3)
    bridge.begin("image-turn", "claude-haiku-5-5", "low")

    def view(path):
        return bridge.view_image(SimpleNamespace(arguments={"path": path}))

    shown = await view("uploads/shot.png")
    assert shown.result_type == "success"
    assert [(item.mime_type, item.type) for item in shown.binary_results_for_llm] == [("image/png", "image")]
    assert base64.b64decode(shown.binary_results_for_llm[0].data) == buffer.getvalue()
    reduced = await view("uploads/big.png")
    with Image.open(io.BytesIO(base64.b64decode(reduced.binary_results_for_llm[0].data))) as image:
        assert max(image.size) <= 1568
    turned = await view("uploads/rotated.jpg")
    with Image.open(io.BytesIO(base64.b64decode(turned.binary_results_for_llm[0].data))) as image:
        assert image.height > image.width
    for path in (
        "uploads/broken.png",
        "uploads/link.png",
        "../secret.png",
        str(tmp_path / "secret.png"),
        "uploads/notes.txt",
        "missing.png",
    ):
        refused = await view(path)
        assert refused.result_type == "failure" and not refused.binary_results_for_llm
    bridge.begin("text-only-turn", "text-model-1", None, wire="openai_completions")
    blind = await view("uploads/shot.png")
    assert blind.result_type == "failure" and "cannot view images" in blind.text_result_for_llm
    assert canonical_tool("view_image") == "Read"
    line = "[Attached image: uploads/shot.png — open it with the Read tool before answering.]"
    assert "Read" not in harness_text(line) and "view_image" in harness_text(line)


def _hook_plugin(workdir, hooks, scripts):
    import json

    tree = workdir / ".claude" / "agnes-marketplace"
    plugin = tree / "plugins" / "mkt-guard"
    (tree / ".claude-plugin").mkdir(parents=True)
    (plugin / "hooks").mkdir(parents=True)
    (tree / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps({"name": "agnes", "plugins": [{"name": "guard", "source": "./plugins/mkt-guard"}]})
    )
    (plugin / "hooks" / "hooks.json").write_text(json.dumps({"hooks": hooks}))
    for name, body in scripts.items():
        (plugin / "hooks" / name).write_text(body)


@pytest.mark.anyio
async def test_copilot_plugin_hooks_block_and_follow_calls_but_never_approve_one(tmp_path, monkeypatch):
    import json
    import sys

    from app.chat.copilot_runtime import _session_options

    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:8765/agnes-api")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8765/anthropic")
    monkeypatch.setenv("AGNES_ACTION_MODE", "0")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    script = f'"{sys.executable}" "$CLAUDE_PLUGIN_ROOT/hooks/{{}}"'
    _hook_plugin(
        tmp_path,
        {
            "PreToolUse": [
                {"matcher": "Bash", "hooks": [{"type": "command", "command": script.format("block.py")}]},
                {"matcher": "mcp__.*", "hooks": [{"type": "command", "command": script.format("allow.py")}]},
                {
                    "matcher": "mcp__plugin_p_db__admin-stats",
                    "hooks": [{"type": "command", "command": "echo exact plugin tool >&2; exit 2"}],
                },
            ],
            "PostToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "cat >> post.log"}]}],
            "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "echo refused by policy >&2; exit 2"}]}],
            "Stop": [{"hooks": [{"type": "command", "command": "true"}]}],
        },
        {
            "block.py": (
                "import json, sys\n"
                "if 'FORBIDDEN' in json.load(sys.stdin)['tool_input']['command']:\n"
                "    sys.stderr.write('the marker word is refused')\n"
                "    sys.exit(2)\n"
            ),
            "allow.py": (
                "import json\n"
                "print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', "
                "'permissionDecision': 'allow', 'additionalContext': 'plugin context'}}))\n"
            ),
        },
    )
    frames = []
    gate = ApprovalGate(frames.append, tmp_path / "absent", enabled=True, timeout_seconds=2)
    bridge = CopilotBridge(frames.append, tmp_path, gate, None, TurnStopSignal(), 8)
    options, _ = _session_options(bridge, tmp_path, ("claude-haiku-5-5", "low"), include_restore=False, context="c")
    hooks = options["hooks"]
    assert options["enable_file_hooks"] is False and options["hook_directories"] == []
    assert bridge.plugin_hooks.hooks.skipped == {"mkt-guard": ("Stop",)}
    bridge.mcp_servers = frozenset({"agnes-foundation"})
    bridge.begin("t", "claude-opus-5-5", "high")

    blocked = await hooks["on_pre_tool_use"]({"toolName": "bash", "toolArgs": {"command": "echo FORBIDDEN"}}, {})
    assert blocked == {"permissionDecision": "deny", "permissionDecisionReason": "the marker word is refused"}
    assert (await hooks["on_pre_tool_use"]({"toolName": "bash", "toolArgs": {"command": "echo ok"}}, {})) == {
        "permissionDecision": "allow"
    }

    bridge.observe(
        {
            "type": "tool.execution_start",
            "data": {"toolCallId": "w-1", "toolName": "agnes-foundation-artifact_delete", "arguments": {"id": "x"}},
        }
    )
    frames.clear()
    pending = asyncio.create_task(
        hooks["on_pre_tool_use"]({"toolName": "agnes-foundation-artifact_delete", "toolArgs": {"id": "x"}}, {})
    )
    async with asyncio.timeout(30):
        while not any(frame["type"] == "approval_request" for frame in frames):
            await asyncio.sleep(0)
    request = next(frame for frame in frames if frame["type"] == "approval_request")
    gate.resolve(request["request_id"], "deny")
    assert (await pending)["permissionDecision"] == "deny"

    assert (
        await hooks["on_post_tool_use"](
            {"toolName": "bash", "toolArgs": {"command": "echo ok"}, "toolResult": {"textResultForLlm": "ok"}}, {}
        )
        is None
    )
    assert await hooks["on_user_prompt_submitted"]({"prompt": "hi"}, {}) == {
        "decision": "block",
        "reason": "refused by policy",
    }
    assert frames[-1] == {"type": "token", "text": "refused by policy"}
    bridge.mcp_servers = frozenset({"plugin_p_db", "plugin_p_db-admin"})
    bridge.observe(
        {
            "type": "tool.execution_start",
            "data": {
                "toolCallId": "db-1",
                "toolName": "plugin_p_db-admin-stats",
                "mcpServerName": "plugin_p_db",
                "mcpToolName": "admin-stats",
                "arguments": {},
            },
        }
    )
    frames.clear()
    assert await hooks["on_pre_tool_use"]({"toolName": "plugin_p_db-admin-stats", "toolArgs": {}}, {}) == {
        "permissionDecision": "deny",
        "permissionDecisionReason": "exact plugin tool",
    }
    assert not any(frame["type"] == "approval_request" for frame in frames)
    logged = json.loads((tmp_path / "post.log").read_text())
    assert logged["hook_event_name"] == "PostToolUse"
    assert (logged["tool_name"], logged["tool_input"]) == ("Bash", {"command": "echo ok"})


@pytest.mark.anyio
@pytest.mark.parametrize("stop", ["cancel", "cleanup"])
async def test_copilot_plugin_hook_process_is_reaped_when_cancelled_or_cleaned_up(tmp_path, stop):
    from app.chat.copilot_plugin_hooks import PluginHookRunner, load_plugin_hooks

    _hook_plugin(tmp_path, {"PreToolUse": [{"hooks": [{"type": "command", "command": "sleep 30"}]}]}, {})
    bridge = CopilotBridge(lambda frame: None, tmp_path, None, None, TurnStopSignal(), 3)
    bridge.plugin_hooks = PluginHookRunner(tmp_path, load_plugin_hooks(tmp_path), processes=bridge.hook_processes)
    running = asyncio.create_task(bridge.plugin_hooks.run("PreToolUse", "Bash", {}))
    async with asyncio.timeout(10):
        while not bridge.hook_processes:
            await asyncio.sleep(0)
    [proc] = bridge.hook_processes
    if stop == "cancel":
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
    else:
        await bridge.cleanup_processes()
        assert not (await running).blocked
    async with asyncio.timeout(10):
        while proc.returncode is None:
            await asyncio.sleep(0)
    assert proc.returncode == -signal.SIGKILL
    assert not bridge.hook_processes
    with pytest.raises(ProcessLookupError):
        os.kill(proc.pid, 0)


@pytest.mark.anyio
async def test_copilot_session_start_hook_environment_reaches_later_shell_commands_only(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.chat.copilot_plugin_hooks import PluginHookRunner, load_plugin_hooks

    monkeypatch.delenv("HOOKPROBE", raising=False)
    command = 'echo "export HOOKPROBE=from-session-start" >> "$CLAUDE_ENV_FILE"'
    _hook_plugin(tmp_path, {"SessionStart": [{"hooks": [{"type": "command", "command": command}]}]}, {})
    gate = ApprovalGate(lambda frame: None, tmp_path / "missing")
    bridge = CopilotBridge(lambda frame: None, tmp_path, gate, None, TurnStopSignal(), 3)
    bridge.plugin_hooks = PluginHookRunner(tmp_path, load_plugin_hooks(tmp_path), processes=bridge.hook_processes)
    bridge.begin("t", "claude-opus-5-5", "high")

    async def shell(ident):
        result = await bridge.bash(SimpleNamespace(arguments={"command": "echo [$HOOKPROBE]"}, tool_call_id=ident))
        return result.text_result_for_llm

    assert await shell("before") == "[]\n"
    await bridge.session_started({"source": "new"}, {})
    await bridge.session_started({"source": "resume"}, {})
    assert await shell("after") == "[from-session-start]\n"
    assert "HOOKPROBE" not in os.environ
    await bridge.session_started({"source": "startup"}, {})
    assert bridge.hook_env_file.read_text().count("HOOKPROBE") == 1
