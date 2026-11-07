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
UNDERSPECIFIED = re.compile(r"^\s*how (?:is|are) (?:the )?(?P<subject>.+?) doing\W*$", re.IGNORECASE)
QUESTION_CALL = "call_question"
STORE_TOPICS = {
    "Latest review rating": ("How the latest store review scored it", ("scored", "rated")),
    "Operations lead": ("Who runs the store day to day", ("operations lead",)),
    "Products stocked": ("What the stocking plan puts on its shelves", ("stocks",)),
}
_answers: dict[tuple[str, str], asyncio.Future[dict[str, str] | None]] = {}
_early: dict[tuple[str, str], dict[str, str] | None] = {}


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
    rows: list[Any] = next(
        (value[key] for key in ("results", "subjects", "facts", "items", "nodes") if value.get(key)), []
    )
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


def clarifying_question(question: str) -> dict[str, Any] | None:
    match = UNDERSPECIFIED.match(question)
    if match is None:
        return None
    options = [{"label": label, "description": text} for label, (text, _) in STORE_TOPICS.items()]
    asked = f"What do you want to know about {match.group('subject')}?"
    return {"question": asked, "header": "Topic", "options": options, "multiSelect": False}


def topic_filter(answers: dict[str, str] | None) -> tuple[str, ...]:
    chosen = set((answers or {}).values())
    return tuple(word for label, (_, words) in STORE_TOPICS.items() if label in chosen for word in words)


async def await_answers(chat_id: str, call_id: str) -> dict[str, str] | None:
    key = (chat_id, call_id)
    if key in _early:
        return _early.pop(key)
    future: asyncio.Future[dict[str, str] | None] = asyncio.get_running_loop().create_future()
    _answers[key] = future
    try:
        return await asyncio.wait_for(future, timeout=stub._APPROVAL_TIMEOUT_SECONDS)
    except TimeoutError:
        return None
    finally:
        _answers.pop(key, None)


async def approval(chat_id: str, request: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    stub._verify_session_jwt(authorization)
    body = await request.json()
    call_id = str(body.get("toolUseId") or body.get("toolCallId") or "")
    if call_id != QUESTION_CALL:
        return await stub.approval(chat_id, _replayed(request, body), authorization)
    answers = body.get("answers") if body.get("approved") else None
    picked = {str(k): str(v) for k, v in answers.items()} if isinstance(answers, dict) else None
    future = _answers.get((chat_id, call_id))
    if future is not None and not future.done():
        future.set_result(picked)
    else:
        _early[(chat_id, call_id)] = picked
    return {"success": True, "toolUseId": call_id, "approved": picked is not None}


def _replayed(request: Request, body: dict[str, Any]) -> Request:
    payload = json.dumps(body).encode()

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": payload, "more_body": False}

    return Request(request.scope, receive)


async def graph_turn(credential: str, question: str, keep: tuple[str, ...] = ()) -> tuple[list[dict[str, Any]], str]:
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
            events.append(stub._tool_call(call_id, f"mcp__host__{name}", arguments))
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
    unique = [q for q in dict.fromkeys(quotes) if not keep or any(k in q.lower() for k in keep)]
    return events, " ".join(unique) if unique else NOT_FOUND


async def chat(request: Request, authorization: str | None = Header(default=None)) -> StreamingResponse:
    claims = stub._verify_session_jwt(authorization)
    body = await request.json()
    if not body.get("id"):
        raise HTTPException(status_code=400, detail="missing_session_id")
    question = stub._user_text(body)
    credential = str(claims.get("downstream_credential") or "")
    chat_id = str(body["id"])
    clarify = clarifying_question(question) if body.get("supportsApprovalRequestedEvent") else None
    stub._touch_sandbox(chat_id)

    async def turn() -> AsyncIterator[dict[str, Any]]:
        keep: tuple[str, ...] = ()
        if clarify is not None:
            yield stub._tool_call(QUESTION_CALL, "AskUserQuestion", {"questions": [clarify]})
            yield {"type": "tool-approval-request", "toolCallId": QUESTION_CALL}
            answers = await await_answers(chat_id, QUESTION_CALL)
            yield stub._tool_output(QUESTION_CALL, {"answers": answers or {}})
            keep = topic_filter(answers)
        events, answer = await graph_turn(credential, question, keep)
        for event in stub._assign_part_ids([*events, stub._text(answer), {"type": "finish"}]):
            yield event

    async def stream() -> AsyncIterator[bytes]:
        yield stub._record({"type": "start"})
        announced: set[str] = set()
        async for event in turn():
            if event.get("type") == "tool-input-available" and event["toolCallId"] not in announced:
                announced.add(event["toolCallId"])
                yield stub._record(stub._tool_start(event["toolCallId"], event["toolName"]))
            yield stub._record(event)
            await asyncio.sleep(0)

    return StreamingResponse(stream(), media_type="text/event-stream")


REPLACED = ("/api/chat", "/api/chat/{chat_id}/approval")
stub.app.router.routes = [route for route in stub.app.router.routes if getattr(route, "path", "") not in REPLACED]
stub.app.add_api_route("/api/chat", chat, methods=["POST"])
stub.app.add_api_route("/api/chat/{chat_id}/approval", approval, methods=["POST"])

if __name__ == "__main__":
    uvicorn.run(
        stub.app, host=os.environ.get("KAI_STUB_HOST", "127.0.0.1"), port=int(os.environ.get("KAI_STUB_PORT", "3015"))
    )
