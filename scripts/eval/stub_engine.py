from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx
import uvicorn
from fastapi import Header, HTTPException, Request
from fastapi.responses import StreamingResponse

from services.kai_engine_stub import api as stub

PROTOCOL_VERSION = "2025-06-18"
NOT_FOUND = "I could not find that in the company's knowledge graph."
NAME = re.compile(r"\b[A-Z][\w'-]*(?:\s+(?:[A-Z][\w'-]*|\d+))*")
STOP_WORDS = {"Which", "Who", "What", "When", "How", "Where", "Does", "Do", "Is", "The"}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def question_names(question: str) -> list[str]:
    names = []
    for match in NAME.findall(question):
        words = match.split()
        while words and words[0] in STOP_WORDS:
            words.pop(0)
        if words:
            names.append(" ".join(words))
    return list(dict.fromkeys(names))


def quotes_in(value: Any) -> list[str]:
    if isinstance(value, dict):
        found = [str(value["quote"])] if isinstance(value.get("quote"), str) else []
        for child in value.values():
            found += quotes_in(child)
        return found
    if isinstance(value, list):
        return [quote for child in value for quote in quotes_in(child)]
    return []


def subject_ids(value: Any) -> list[str]:
    if not isinstance(value, dict):
        return []
    rows: list[Any] = next((value[key] for key in ("results", "subjects", "facts", "items", "nodes") if value.get(key)), [])
    return [
        str(row.get("subject_id") or row.get("id"))
        for row in rows
        if isinstance(row, dict) and (row.get("subject_id") or row.get("id"))
    ]


def _payload(response: httpx.Response) -> dict[str, Any]:
    if "text/event-stream" not in response.headers.get("content-type", ""):
        return dict(response.json())
    data = [line[5:].strip() for line in response.text.splitlines() if line.startswith("data:")]
    return dict(json.loads(data[-1]))


class Broker:
    def __init__(self, client: httpx.AsyncClient, ticket: str) -> None:
        self.client = client
        self.headers = {**HEADERS, "Authorization": f"Bearer {ticket}"}
        self.next_id = 0

    async def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.next_id += 1
        body = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params}
        response = await self.client.post("/api/kai/mcp", headers=self.headers, json=body)
        response.raise_for_status()
        if "mcp-session-id" in response.headers:
            self.headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
        payload = _payload(response)
        if "error" in payload:
            raise RuntimeError(str(payload["error"]))
        return dict(payload["result"])

    async def start(self) -> None:
        info = {"name": "eval-stub-engine", "version": "1"}
        await self._rpc("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": info})
        note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        await self.client.post("/api/kai/mcp", headers=self.headers, json=note)

    async def tools(self) -> set[str]:
        return {str(t["name"]) for t in (await self._rpc("tools/list", {}))["tools"]}

    async def call(self, name: str, arguments: dict[str, Any]) -> tuple[Any, bool]:
        result = await self._rpc("tools/call", {"name": name, "arguments": arguments})
        text = "".join(str(block.get("text") or "") for block in result.get("content") or [])
        try:
            parsed: Any = json.loads(text)
        except ValueError:
            parsed = text
        return result.get("structuredContent") or parsed, bool(result.get("isError"))


async def graph_turn(credential: str, question: str) -> tuple[list[dict[str, Any]], str]:
    base_url = os.environ["STUB_AGNES_URL"]
    events: list[dict[str, Any]] = []
    quotes: list[str] = []
    ordinal = 0
    async with httpx.AsyncClient(base_url=base_url, timeout=120.0) as client:
        tickets = await client.post("/api/kai/tickets", headers={"Authorization": f"Bearer {credential}"})
        tickets.raise_for_status()
        broker = Broker(client, str(tickets.json()["mcp"]))
        await broker.start()
        offered = await broker.tools()

        async def use(name: str, arguments: dict[str, Any]) -> Any:
            nonlocal ordinal
            ordinal += 1
            call_id = f"call_{ordinal}"
            result, failed = await broker.call(name, arguments)
            events.append(stub._tool_call(call_id, f"mcp__agnes__{name}", arguments))
            if failed:
                events.append(stub._tool_error(call_id, json.dumps(result, default=str)))
            else:
                events.append(stub._tool_output(call_id, stub._mcp_envelope(result)))
            return None if failed else result

        if "graph_search" not in offered:
            return events, NOT_FOUND
        for name in question_names(question):
            found = await use("graph_search", {"q": name, "include_claims": 3})
            quotes += quotes_in(found)
            for subject in subject_ids(found)[:5]:
                quotes += quotes_in(await use("graph_neighbors", {"subject_id": subject, "include_claims": 3}))
                quotes += quotes_in(await use("graph_claims", {"subject_id": subject}))
    unique = list(dict.fromkeys(quotes))
    return events, " ".join(unique) if unique else NOT_FOUND


async def chat(request: Request, authorization: str | None = Header(default=None)) -> StreamingResponse:
    claims = stub._verify_session_jwt(authorization)
    body = await request.json()
    if not body.get("id"):
        raise HTTPException(status_code=400, detail="missing_session_id")
    question = stub._user_text(body)
    credential = str(claims.get("downstream_credential") or "")
    events, answer = await graph_turn(credential, question)
    events = stub._assign_part_ids([*events, stub._text(answer), {"type": "finish"}])
    stub._touch_sandbox(str(body["id"]))

    async def stream() -> AsyncIterator[bytes]:
        yield stub._record({"type": "start"})
        announced: set[str] = set()
        for event in events:
            if event.get("type") == "tool-input-available" and event["toolCallId"] not in announced:
                announced.add(event["toolCallId"])
                yield stub._record(stub._tool_start(event["toolCallId"], event["toolName"]))
            yield stub._record(event)
            await asyncio.sleep(0)

    return StreamingResponse(stream(), media_type="text/event-stream")


stub.app.router.routes = [route for route in stub.app.router.routes if getattr(route, "path", "") != "/api/chat"]
stub.app.add_api_route("/api/chat", chat, methods=["POST"])

if __name__ == "__main__":
    uvicorn.run(
        stub.app, host=os.environ.get("KAI_STUB_HOST", "127.0.0.1"), port=int(os.environ.get("KAI_STUB_PORT", "3015"))
    )
