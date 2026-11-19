from __future__ import annotations

import logging
from typing import Any, Optional

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_AUTHORIZATION = b"authorization"
_CONTENT_TYPE = b"content-type"
_TOOL_HEADER = b"x-agnes-tool"
_REPLAY_REFUSED = "admin_change_replay_refused"


def _header(scope, name: bytes) -> str:
    for key, value in scope.get("headers") or ():
        if key == name:
            return value.decode("latin-1")
    return ""


def _switch_on() -> bool:
    from app.auth.admin_gate import CHAT_ADMIN_WRITES_SWITCH
    from app.switches import switch_value

    try:
        return bool(switch_value(CHAT_ADMIN_WRITES_SWITCH))
    except KeyError:
        return False


def _payload(scope) -> Optional[dict]:
    from app.auth.dependencies import bearer_token
    from app.auth.jwt import verify_token

    raw = _header(scope, _AUTHORIZATION)
    token = bearer_token(raw) if raw else None
    if not token or token.count(".") != 2:
        return None
    return verify_token(token)


async def _buffer(receive) -> tuple[list[dict], int, bool]:
    from app.chat.admin_changes import MAX_BODY_BYTES

    messages: list[dict] = []
    size = 0
    while True:
        message = await receive()
        if message.get("type") != "http.request":
            messages.append(message)
            return messages, size, False
        messages.append(message)
        size += len(message.get("body") or b"")
        if not message.get("more_body", False):
            return messages, size, True
        if size > MAX_BODY_BYTES:
            return messages, size, False


def _replaying(messages: list[dict], receive):
    queue = list(messages)

    async def replay() -> dict:
        if queue:
            return queue.pop(0)
        return await receive()

    return replay


def _body_of(messages: list[dict]) -> bytes:
    return b"".join(m.get("body") or b"" for m in messages if m.get("type") == "http.request")


def _refusal(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"detail": {"code": code, "message": message}}, status_code=status)


def _path_params(app: Any, method: str, path: str) -> dict[str, str]:
    from app.auth.admin_routes import matching_routes

    for route in matching_routes(app, method, path):
        match = route.path_regex.match(path)
        if match:
            return {k: str(v) for k, v in match.groupdict().items()}
    return {}


class ChatAdminChangeMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or (scope.get("method") or "").upper() in _SAFE_METHODS or not _switch_on():
            await self.app(scope, receive, send)
            return
        payload = _payload(scope)
        if payload is None:
            await self.app(scope, receive, send)
            return
        from app.auth.admin_gate import ADMIN_CHANGE_CLAIM
        from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM

        if ADMIN_CHANGE_CLAIM in payload:
            await self._replay(scope, receive, send, payload)
            return
        if payload.get(ADMIN_GATE_CLOSED_CLAIM) is not True or payload.get("scope") != "chat":
            await self.app(scope, receive, send)
            return
        await self._classified(scope, receive, send, payload)

    def _held(self, scope, messages: list[dict], app: Any):
        from app.chat.admin_changes import HeldRequest

        method = scope["method"].upper()
        path = scope["path"]
        return HeldRequest(
            method=method,
            path=path,
            raw_query=(scope.get("query_string") or b"").decode("latin-1"),
            content_type=_header(scope, _CONTENT_TYPE),
            body=_body_of(messages),
            path_params=_path_params(app, method, path),
        )

    async def _replay(self, scope, receive, send, payload: dict) -> None:
        from datetime import UTC, datetime

        from app.auth.admin_gate import ADMIN_CHANGE_MARK, open_for_request, reset_for_request
        from app.chat.admin_changes import verify_replay
        from src.audit_context import admin_change_attribution

        messages, _size, complete = await _buffer(receive)
        refused = _refusal(401, _REPLAY_REFUSED, "This admin change credential cannot be used for this request.")
        if not complete:
            await refused(scope, receive, send)
            return
        held = self._held(scope, messages, scope["app"])
        change_id = str(payload.get(ADMIN_CHANGE_MARK) or "")
        jti = str(payload.get("jti") or "")
        row = await run_in_threadpool(
            lambda: verify_replay(change_id=change_id, jti=jti, held=held, now=datetime.now(UTC))
        )
        user_id, session_id = str(payload.get("sub") or ""), str(payload.get("chat_session_id") or "")
        if (
            not row
            or str(row.get("user_id")) != user_id
            or str(row.get("chat_session_id")) != session_id
            or not user_id
            or not session_id
        ):
            await refused(scope, receive, send)
            return
        scope.setdefault("state", {})[ADMIN_CHANGE_MARK] = {
            "id": change_id,
            "category": row["category"],
            "policy": "ask",
            "approved": True,
            "user_id": user_id,
            "chat_session_id": session_id,
        }
        gate = open_for_request()
        try:
            with admin_change_attribution(change_id, session_id):
                await self.app(scope, _replaying(messages, receive), send)
        finally:
            reset_for_request(gate)

    async def _classified(self, scope, receive, send, payload: dict) -> None:
        from app.auth.admin_gate import chat_admin_change_eligibility
        from app.auth.admin_routes import classify
        from app.chat.admin_changes import FIXED_REFUSAL, refuse

        app = scope["app"]
        method = scope["method"].upper()
        path = scope["path"]
        rc = await run_in_threadpool(classify, app, method, path)
        if rc.kind == "pass":
            await self.app(scope, receive, send)
            return
        verdict = await run_in_threadpool(chat_admin_change_eligibility, payload, method)
        if verdict is None:
            await self.app(scope, receive, send)
            return
        user_id, session_id = str(payload["sub"]), str(payload["chat_session_id"])
        template = f"{method} {rc.template}"
        if verdict != "eligible":
            if rc.kind == "admin_on_refusal":
                await self.app(scope, receive, send)
                return
            await run_in_threadpool(
                lambda: refuse(session_id=session_id, user_id=user_id, route_template=template, reason=verdict)
            )
            await _refusal(403, "admin_change_unavailable", FIXED_REFUSAL)(scope, receive, send)
            return
        if rc.kind == "fixed_deny":
            await self._refuse_fixed(scope, receive, send, session_id, user_id, template, rc.reason)
            return
        messages, _size, complete = await _buffer(receive)
        replay = _replaying(messages, receive)
        held = self._held(scope, messages, app)
        from app.chat.admin_changes import holdable

        if not complete or not holdable(held):
            if rc.kind == "admin_on_refusal":
                await self.app(scope, replay, send)
                return
            await self._refuse_hold(scope, receive, send, session_id, user_id, template, "body_not_holdable")
            return
        if rc.needs_body:
            from app.auth.admin_routes import classify_body
            from app.chat.admin_changes import parsed_body

            parsed = parsed_body(held)

            rc = classify_body(rc, parsed, method)
            if rc.kind == "fixed_deny":
                await self._refuse_fixed(scope, receive, send, session_id, user_id, template, rc.reason)
                return
        ctx = _Ctx(scope, messages, receive, send, payload, user_id, session_id, template, held, rc.category or "")
        if rc.kind == "admin":
            await self._decide(ctx)
            return
        await self._on_refusal(ctx)

    async def _refuse_fixed(self, scope, receive, send, session_id, user_id, template, reason) -> None:
        from app.chat.admin_changes import FIXED_REFUSAL, refuse

        await run_in_threadpool(
            lambda: refuse(session_id=session_id, user_id=user_id, route_template=template, reason=f"fixed:{reason}")
        )
        await _refusal(403, "admin_change_fixed", FIXED_REFUSAL)(scope, receive, send)

    async def _refuse_hold(self, scope, receive, send, session_id, user_id, template, reason) -> None:
        from app.chat.admin_changes import refusal_for_reason, refuse

        await run_in_threadpool(
            lambda: refuse(session_id=session_id, user_id=user_id, route_template=template, reason=reason)
        )
        error = refusal_for_reason(reason)
        await _refusal(error.status, error.code, error.message)(scope, receive, send)

    async def _on_refusal(self, ctx: "_Ctx") -> None:
        from app.auth.admin_gate import open_withheld_box, reset_withheld_box, withheld_kinds

        held_back: list[dict] = []
        state = {"drop": False, "decided": False}

        async def gated_send(message) -> None:
            if not state["decided"]:
                if message["type"] != "http.response.start":
                    held_back.append(message)
                    return
                state["decided"] = True
                if message["status"] == 403 and withheld_kinds():
                    state["drop"] = True
                    return
                await ctx.send(message)
                for queued in held_back:
                    await ctx.send(queued)
                return
            if state["drop"]:
                return
            await ctx.send(message)

        box = open_withheld_box()
        try:
            await self.app(ctx.scope, _replaying(ctx.messages, ctx.receive), gated_send)
        finally:
            reset_withheld_box(box)
        if state["drop"]:
            await self._decide(ctx)

    async def _decide(self, ctx: "_Ctx") -> None:
        from app.chat.admin_changes import POLICY_REFUSAL, evaluate, refuse

        initiator, tool_name = _initiator(ctx.scope)
        try:
            decision = await run_in_threadpool(
                lambda: evaluate(
                    session_id=ctx.session_id,
                    user_id=ctx.user_id,
                    category=ctx.category,
                    route_template=ctx.template,
                    held=ctx.held,
                )
            )
        except Exception:
            logger.warning("chat admin change evaluation failed for %s", ctx.template, exc_info=True)
            await _refusal(403, "admin_change_unavailable", POLICY_REFUSAL.format(category=ctx.category))(
                ctx.scope, ctx.receive, ctx.send
            )
            return
        if decision.policy == "deny":
            await run_in_threadpool(
                lambda: refuse(
                    session_id=ctx.session_id,
                    user_id=ctx.user_id,
                    route_template=ctx.template,
                    reason=f"policy:{ctx.category}",
                )
            )
            await _refusal(403, "admin_change_policy_deny", POLICY_REFUSAL.format(category=ctx.category))(
                ctx.scope, ctx.receive, ctx.send
            )
            return
        if decision.policy == "allow":
            await self._run_allowed(ctx, initiator, tool_name)
            return
        await self._hold(ctx, decision, initiator, tool_name)

    async def _hold(self, ctx: "_Ctx", decision, initiator: str, tool_name: Optional[str]) -> None:
        from app.chat.admin_changes import HEADER, HoldRefused, hold, pending_body

        try:
            row = await run_in_threadpool(
                lambda: hold(
                    session_id=ctx.session_id,
                    user_id=ctx.user_id,
                    category=ctx.category,
                    decision=decision,
                    initiator=initiator,
                    tool_name=tool_name,
                    route_template=ctx.template,
                    held=ctx.held,
                )
            )
        except HoldRefused as error:
            await _refusal(error.status, error.code, error.message)(ctx.scope, ctx.receive, ctx.send)
            return
        await JSONResponse(pending_body(row), status_code=202, headers={HEADER: row["id"]})(
            ctx.scope, ctx.receive, ctx.send
        )

    async def _run_allowed(self, ctx: "_Ctx", initiator: str, tool_name: Optional[str]) -> None:
        from app.auth.admin_gate import ADMIN_CHANGE_MARK, open_for_request, reset_for_request
        from app.chat.admin_changes import new_change_id, trace_allow
        from src.audit_context import admin_change_attribution

        change_id = new_change_id()
        ctx.scope.setdefault("state", {})[ADMIN_CHANGE_MARK] = {
            "id": change_id,
            "category": ctx.category,
            "policy": "allow",
            "user_id": ctx.user_id,
            "chat_session_id": ctx.session_id,
        }
        captured: dict[str, Any] = {"status": None}

        async def capturing_send(message) -> None:
            if message["type"] == "http.response.start":
                captured["status"] = message["status"]
            await ctx.send(message)

        failed = False
        gate = open_for_request()
        try:
            with admin_change_attribution(change_id, ctx.session_id):
                await self.app(ctx.scope, _replaying(ctx.messages, ctx.receive), capturing_send)
        except BaseException:
            failed = True
            raise
        finally:
            reset_for_request(gate)
            status = captured["status"]
            try:
                await run_in_threadpool(
                    lambda: trace_allow(
                        change_id=change_id,
                        session_id=ctx.session_id,
                        user_id=ctx.user_id,
                        category=ctx.category,
                        initiator=initiator,
                        tool_name=tool_name,
                        route_template=ctx.template,
                        held=ctx.held,
                        status=status,
                        failed=failed or status is None or status >= 400,
                    )
                )
            except Exception:
                logger.warning("admin change %s: trace failed", change_id, exc_info=True)


class _Ctx:
    def __init__(self, scope, messages, receive, send, payload, user_id, session_id, template, held, category):
        self.scope = scope
        self.messages = messages
        self.receive = receive
        self.send = send
        self.payload = payload
        self.user_id = user_id
        self.session_id = session_id
        self.template = template
        self.held = held
        self.category = category


def _initiator(scope) -> tuple[str, Optional[str]]:
    from src.audit_context import broker_replay_session

    if broker_replay_session():
        return "command", None
    tool = _header(scope, _TOOL_HEADER).strip()
    return "tool", (tool[:200] or None)
