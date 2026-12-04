from __future__ import annotations

import asyncio
import time
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse

from app.api.computers import _mapped, owned_computer, require_computers_enabled
from app.auth.dependencies import _get_db, get_current_user, non_interactive_credential_kind, require_session_token
from app.auth.human_witnessed import deny_non_human
from app.auth.session_principal import PRINCIPAL_TYPES
from services.computers_runner import relay
from src.computers import service
from src.computers.config import enabled, settings
from src.computers.errors import ComputerError
from src.repositories import computers_repo

router = APIRouter(tags=["computers"])

SCREEN_PAGE = "agnes-screen.html"
HTTP_TOUCH_INTERVAL_SECONDS = 60.0
MIN_WS_TOUCH_SECONDS = 60.0
_last_http_touch: dict[str, float] = {}


def _touch_asset(row: dict) -> None:
    now = time.monotonic()
    if now - _last_http_touch.get(row["id"], -HTTP_TOUCH_INTERVAL_SECONDS) < HTTP_TOUCH_INTERVAL_SECONDS:
        return
    _last_http_touch[row["id"]] = now
    service.touch(row)


def _ws_touch_seconds() -> float:
    return max(settings().idle_stop_minutes * 30.0, MIN_WS_TOUCH_SECONDS)


async def _keep_awake(row: dict) -> None:
    while True:
        await asyncio.sleep(_ws_touch_seconds())
        await asyncio.to_thread(service.touch, row)


@cache
def _screen_page() -> str:
    return (Path(__file__).with_name("computer_screen.html")).read_text(encoding="utf-8")


def _is_screen_page(raw: str) -> bool:
    from src.computers.screens import view_port_index

    _, rest = view_port_index(raw)
    return rest == SCREEN_PAGE


def _with_query(target: str, query: str) -> str:
    return f"{target}?{query}" if query else target


def _resolve_ws_user(websocket: WebSocket) -> dict | None:
    conn_cm = contextmanager(_get_db)
    try:
        with conn_cm() as conn:
            user = get_current_user(websocket, websocket.headers.get("authorization"), conn)
    except HTTPException:
        return None
    if isinstance(user, PRINCIPAL_TYPES) or getattr(websocket.state, "chat_session_id", None):
        return None
    if non_interactive_credential_kind(websocket) is not None:
        return None
    return user


def _raw_remainder(scope: dict, computer_id: str, decoded: str) -> str:
    raw = scope.get("raw_path")
    if not raw:
        return decoded
    marker = f"/computers/{computer_id}/view/".encode()
    index = raw.find(marker)
    if index < 0:
        return decoded
    return raw[index + len(marker) :].decode("latin-1")


def _same_origin(websocket: WebSocket) -> bool:
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    return urlsplit(origin).netloc == websocket.headers.get("host", "")


def _lookup_for_ws(computer_id: str, user: dict) -> dict | None:
    row = computers_repo().get(computer_id)
    if row is None or row["owner_user_id"] != user["id"] or row["status"] != "running":
        return None
    service.touch(row)
    return row


@router.get(
    "/computers/{computer_id}/view/{path:path}",
    include_in_schema=False,
    response_class=HTMLResponse,
    dependencies=[Depends(require_computers_enabled)],
)
async def view_http(request: Request, computer_id: str, path: str, user: dict = Depends(require_session_token)) -> Any:
    deny_non_human(user, request, what="The computer screen")

    raw = _raw_remainder(request.scope, computer_id, path)

    def prepare() -> tuple[str, dict[str, str]]:
        with _mapped():
            row = owned_computer(computer_id, user)
            if row["status"] != "running":
                raise HTTPException(status_code=409, detail="computer_not_running")
            target = service.view_url(row, raw)
            headers = service.view_headers(row)
            _touch_asset(row)
            return target, headers

    target, headers = await asyncio.to_thread(prepare)
    if _is_screen_page(raw):
        return HTMLResponse(_screen_page(), headers={"Cache-Control": "no-store"})
    try:
        return await relay.proxy_http(request, _with_query(target, request.url.query), headers)
    except httpx.HTTPError:
        return JSONResponse(status_code=503, content={"detail": "computers_runner_unavailable"})


@router.websocket("/computers/{computer_id}/view/{path:path}")
async def view_ws(websocket: WebSocket, computer_id: str, path: str) -> None:
    if not enabled():
        await websocket.close(code=4404, reason="computers_disabled")
        return
    user = await asyncio.to_thread(_resolve_ws_user, websocket)
    if user is None or not _same_origin(websocket):
        await websocket.close(code=4403, reason="forbidden")
        return
    row = await asyncio.to_thread(_lookup_for_ws, computer_id, user)
    if row is None:
        await websocket.close(code=4404, reason="computer_not_found")
        return
    raw = _raw_remainder(websocket.scope, computer_id, path)

    def prepare() -> tuple[str, dict[str, str]]:
        return service.view_url(row, raw).replace("http", "ws", 1), service.view_headers(row)

    try:
        target, headers = await asyncio.to_thread(prepare)
    except ComputerError:
        await websocket.close(code=4400, reason="bad_view_request")
        return
    keeper = asyncio.create_task(_keep_awake(row))
    try:
        await relay.proxy_ws(websocket, _with_query(target, websocket.url.query), headers)
    finally:
        keeper.cancel()
