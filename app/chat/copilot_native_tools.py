from __future__ import annotations

import json
import sys
from collections.abc import Awaitable, Callable
from typing import Any

DELEGATION_SERVER = "agnes-delegation"
WALLET_SERVER = "agnes-wallet"
SERVERS = frozenset({DELEGATION_SERVER, WALLET_SERVER})
PREFIXES = tuple(f"{server}-" for server in sorted(SERVERS))
_DELEGATE_SCHEMA = {
    "type": "object",
    "properties": {
        "agent_slug": {"type": "string", "description": "The name, slug or id of the agent to delegate to"},
        "message": {"type": "string", "description": "The request the delegate answers"},
    },
    "required": ["agent_slug", "message"],
}


def _current(bridge: Any, invocation: Any, canonical: str) -> None:
    ident = invocation.tool_call_id
    if (
        not bridge.active
        or not bridge.turn_id
        or bridge.native_session_id is None
        or bridge.cancelled
        or bridge.closing
        or bridge.terminal
        or bridge.stop_signal.stop_requested.is_set()
        or invocation.agent_id is not None
        or invocation.session_id != bridge.native_session_id
        or bridge.tools.get(ident) != canonical
        or bridge.call_inputs.get(ident) != bridge.permission_key(canonical, invocation.arguments or {})
        or ident not in bridge.approved_calls
    ):
        raise RuntimeError("The tool invocation is no longer authorized")


async def _delegate(args: dict) -> dict:
    from app.chat import runner

    return await runner._call_delegation_endpoint(str(args.get("agent_slug", "")), str(args.get("message", "")))


async def _wallet_status(args: dict) -> dict:
    from app.chat import runner

    return await runner._wallet_status()


def specs() -> list[tuple[str, str, str, dict, Callable[[dict], Awaitable[dict]] | Any]]:
    from app.chat import runner

    return [
        (DELEGATION_SERVER, "delegate_to_agent", runner._DELEGATE_TO_AGENT_DESCRIPTION, _DELEGATE_SCHEMA, _delegate),
        (WALLET_SERVER, "paid_fetch", runner._PAID_FETCH_DESCRIPTION, runner._PAID_FETCH_SCHEMA, runner._paid_fetch),
        (
            WALLET_SERVER,
            "wallet_status",
            runner._WALLET_STATUS_DESCRIPTION,
            {"type": "object", "properties": {}},
            _wallet_status,
        ),
        (
            WALLET_SERVER,
            "wallet_discover",
            runner._WALLET_DISCOVER_DESCRIPTION,
            runner._WALLET_DISCOVER_SCHEMA,
            runner._wallet_discover,
        ),
        *(
            (WALLET_SERVER, name, description, schema, handler)
            for name, description, schema, handler in runner._access_tool_specs()
        ),
    ]


def definitions(bridge: Any) -> list[Any]:
    from copilot import Tool, ToolResult

    from app.chat import runner

    tools = []
    for server, name, description, schema, handler in specs():
        canonical = f"mcp__{server}__{name}"

        async def invoke(invocation: Any, _canonical: str = canonical, _name: str = name, _handler=handler) -> Any:
            _current(bridge, invocation, _canonical)
            args = invocation.arguments if isinstance(invocation.arguments, dict) else {}
            try:
                result = await _handler(args)
            except Exception as exc:  # noqa: BLE001
                print(f"{_name} tool failed: {type(exc).__name__}", file=sys.stderr, flush=True)
                result = runner._WALLET_TOOL_FAILED
            return ToolResult(text_result_for_llm=json.dumps(result))

        tools.append(
            Tool(
                name=f"{server}-{name}",
                description=description,
                parameters=schema,
                handler=invoke,
                skip_permission=True,
            )
        )
    return tools
