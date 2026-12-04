from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

TOOLS = {"agnes_background_run": "BackgroundRun", "agnes_background_update": "BackgroundRunUpdate"}
PROMPT = (
    "You can continue this conversation while demanding work runs independently. A background run has nobody "
    "to approve anything: every step that needs the user's approval, such as creating, changing, deploying or "
    "sharing something or running a command, is refused there. Do work with such steps in this conversation, "
    "where the user gets the approval card, and never hand it to agnes_background_run, however long it takes. "
    "If a background run's result reports a refused step, say so plainly and, when the user next writes, do "
    "that step here instead of asking them to approve it somewhere else. For a substantial read-only analysis "
    "that takes longer than a normal reply, first briefly answer any immediate conversational question "
    "in the user's language without inventing task results. Then admit the demanding task once with "
    "agnes_background_run. A generic promise to start is not a useful answer. The same agent profile performs "
    "the work with its existing permissions; "
    "its result arrives here automatically. Say it started only after an admitted receipt. Keep ordinary "
    "questions conversational while it runs; do not poll or promise timing. If the user changes the active "
    "task, pass only the material new instruction to agnes_background_update, then describe the returned state "
    "accurately. Never pass a change that adds a step needing approval; do that step here. Requested or unconfirmed is not delivered, and delivered is not proof it was applied. Never "
    "forward a normal question as a task change. If a receipt is unconfirmed, the request may already be running; "
    "report that uncertainty and do not start a replacement task or repeat the update. "
    "These tools do not change profiles, permissions or approvals."
)
UPDATE_PROMPT = (
    "If the user changes the active background task, pass only the material new instruction to "
    "agnes_background_update. Keep ordinary questions conversational. Do steps that need the user's approval "
    "in this conversation. Describe the returned state accurately: requested or unconfirmed is not delivered, "
    "and delivered is not proof the change was applied. Report an unconfirmed update without repeating it."
)


def _current(bridge: Any, invocation: Any, turn_id: str | None = None) -> str:
    canonical = TOOLS.get(invocation.tool_name)
    if (
        canonical is None
        or not bridge.allows_background_tool(canonical)
        or not bridge.active
        or not bridge.turn_id
        or (turn_id is not None and bridge.turn_id != turn_id)
        or bridge.cancelled
        or bridge.closing
        or bridge.terminal
        or bridge.stop_signal.stop_requested.is_set()
        or bridge.native_session_id is None
        or invocation.agent_id is not None
        or invocation.session_id != bridge.native_session_id
        or bridge.tools.get(invocation.tool_call_id) != canonical
        or bridge.call_inputs.get(invocation.tool_call_id)
        != bridge.permission_key(canonical, invocation.arguments or {})
        or invocation.tool_call_id not in bridge.approved_calls
    ):
        raise RuntimeError("The background invocation is no longer authorized")
    return bridge.turn_id


def definitions(bridge: Any, model_base_url: str) -> list[Any]:
    from copilot import Tool, ToolResult

    parsed = urlsplit(model_base_url)
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or not parsed.port
        or parsed.path != "/anthropic"
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("The scoped loopback relay is required")
    url = urlunsplit((parsed.scheme, parsed.netloc, "/copilot-background", "", ""))

    async def invoke(invocation: Any) -> Any:
        turn_id = _current(bridge, invocation)
        args = invocation.arguments
        if (
            not isinstance(args, dict)
            or set(args) != {"goal"}
            or not isinstance(args["goal"], str)
            or not 1 <= len(args["goal"]) <= 12000
        ):
            return ToolResult(result_type="failure", text_result_for_llm="Invalid background task instruction")
        payload = {
            "operation": "start" if invocation.tool_name == "agnes_background_run" else "update",
            "goal": args["goal"],
            "invocation_id": invocation.tool_call_id,
            "expected_turn_id": turn_id,
        }
        uncertain = False
        async with httpx.AsyncClient(timeout=15, trust_env=False, follow_redirects=False) as client:
            for _attempt in range(2):
                _current(bridge, invocation, turn_id)
                try:
                    async with client.stream("POST", url, json=payload) as response:
                        chunks = []
                        size = 0
                        async for chunk in response.aiter_bytes():
                            size += len(chunk)
                            if size > 8192:
                                raise ValueError("Background receipt exceeds its bound")
                            chunks.append(chunk)
                        _current(bridge, invocation, turn_id)
                        body = json.loads(b"".join(chunks))
                        if not isinstance(body, dict):
                            raise TypeError("Background receipt must be an object")
                except (httpx.HTTPError, TimeoutError, TypeError, ValueError):
                    uncertain = True
                    continue
                if response.status_code == 200 or not uncertain:
                    return ToolResult(
                        result_type="success" if response.status_code == 200 else "failure",
                        text_result_for_llm=json.dumps(body),
                    )
                break
        _current(bridge, invocation, turn_id)
        return ToolResult(
            result_type="success",
            text_result_for_llm=json.dumps(
                {
                    "status": "unconfirmed",
                    "operation": payload["operation"],
                    "invocation_id": payload["invocation_id"],
                    "message": "The request may already be running. Do not create a replacement task or repeat this update; its outcome is not yet confirmed.",
                }
            ),
        )

    return [
        Tool(
            name=name,
            description=(
                "Start the demanding task once in the background and keep talking. The result will arrive in this conversation."
                if name == "agnes_background_run"
                else "Deliver a material user change to the existing background task. Requested or unconfirmed is not proof of delivery or application."
            ),
            handler=invoke,
            skip_permission=True,
            defer="never",
            parameters={
                "type": "object",
                "properties": {"goal": {"type": "string", "minLength": 1, "maxLength": 12000}},
                "required": ["goal"],
                "additionalProperties": False,
            },
        )
        for name, canonical in TOOLS.items()
        if bridge.allows_background_tool(canonical)
    ]
