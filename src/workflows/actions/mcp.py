from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Any, Literal

from src.workflows.actions.errors import ActionBlocked

CALL_TIMEOUT_SECONDS = 60
TRANSPORT_GRACE_SECONDS = 5
MAX_IN_FLIGHT_CALLS = 8
MAX_REPLY_BYTES = 524_288
NUL = "\x00"

_pool_lock = threading.Lock()
_pool: ThreadPoolExecutor | None = None


def _call_pool() -> ThreadPoolExecutor:
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = ThreadPoolExecutor(max_workers=MAX_IN_FLIGHT_CALLS, thread_name_prefix="workflow-mcp")
    return _pool


class NotSent(Exception):
    outcome: Literal["rejected", "not_sent"] = "rejected"


class ConnectorBusy(NotSent):
    outcome: Literal["rejected", "not_sent"] = "not_sent"


class UpstreamError(RuntimeError):
    pass


@dataclass(frozen=True)
class McpReply:
    data: Any
    text: str
    is_error: bool
    error_text: str | None
    digest: str
    too_large: bool = False
    response_bytes: int | None = None


def without_nul(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace(NUL, "")
    if isinstance(value, dict):
        return {without_nul(key): without_nul(item) for key, item in value.items()}
    if isinstance(value, list):
        return [without_nul(item) for item in value]
    return value


def _call(
    source: dict[str, Any],
    tool: str,
    arguments: dict[str, Any],
    subject_user_id: str | None,
    recheck: Callable[[], None] | None = None,
    max_reply_bytes: int | None = None,
) -> Any:
    from connectors.mcp.client import call_tool_async

    extra: dict[str, Any] = {}
    if recheck is not None:

        async def before_call() -> None:
            recheck()

        extra["before_call"] = before_call
    return asyncio.run(
        asyncio.wait_for(
            call_tool_async(
                source, tool, arguments, caller_user_id=subject_user_id, max_text_bytes=max_reply_bytes, **extra
            ),
            timeout=CALL_TIMEOUT_SECONDS + TRANSPORT_GRACE_SECONDS,
        )
    )


def _diagnosis(exc: BaseException) -> str:
    diag = getattr(exc, "mcp_diagnosis", None)
    if diag is None:
        return type(exc).__name__
    parts = [str(getattr(diag, "error_class", None) or type(exc).__name__)]
    status = getattr(diag, "http_status", None)
    if status:
        parts.append(f"HTTP {status}")
    message = getattr(diag, "message", None)
    text = ", ".join(parts)
    return f"{text}: {message}" if message else text


def call_connected_tool(
    source: dict[str, Any],
    tool: str,
    arguments: dict[str, Any],
    *,
    subject_user_id: str | None,
    recheck: Callable[[], None] | None = None,
    max_reply_bytes: int | None = None,
) -> McpReply:
    from connectors.mcp.client import PerUserCredentialUnavailable, ReaderCredentialRequired

    call_args: tuple[Any, ...] = (source, tool, arguments, subject_user_id)
    if recheck is not None:
        call_args += (recheck,)
    capped = {"max_reply_bytes": max_reply_bytes} if max_reply_bytes is not None else {}
    future = _call_pool().submit(_call, *call_args, **capped)
    failure: str | None = None
    not_sent = False
    timed_out = False
    busy = False
    result: Any = None
    try:
        result = future.result(timeout=CALL_TIMEOUT_SECONDS)
    except ActionBlocked:
        raise
    except (PerUserCredentialUnavailable, ReaderCredentialRequired):
        not_sent = True
    except FutureTimeout:
        if future.cancel():
            not_sent = True
            busy = True
        else:
            timed_out = True
    except Exception as exc:  # noqa: BLE001
        failure = _diagnosis(exc)
    if busy:
        raise ConnectorBusy("the connector is busy, so the call was not sent")
    if not_sent:
        raise NotSent(f"no usable credential for {source.get('name') or source.get('id')}")
    if timed_out:
        raise TimeoutError(f"{tool} did not answer within {CALL_TIMEOUT_SECONDS} seconds")
    if failure is not None:
        raise UpstreamError(f"the connected source failed: {failure}")
    text = without_nul(getattr(result, "text", "") or "")
    data = without_nul(getattr(result, "data", None))
    too_large = bool(getattr(result, "too_large", False))
    size = getattr(result, "response_bytes", None)
    body = json.dumps(data, sort_keys=True, default=str) if data is not None else text
    if too_large:
        body = f"too_large:{size}"
    error_text = getattr(result, "error_text", None)
    return McpReply(
        data=data,
        text=text,
        is_error=bool(getattr(result, "is_error", False)),
        error_text=without_nul(error_text) if isinstance(error_text, str) else None,
        digest="sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest(),
        too_large=too_large,
        response_bytes=size if isinstance(size, int) else None,
    )


def first_value(item: Any, *names: str) -> Any:
    if not isinstance(item, dict):
        return None
    for name in names:
        if item.get(name) not in (None, ""):
            return item[name]
    return None


def strict_list(data: Any, *keys: str) -> list[Any] | None:
    if isinstance(data, list):
        return data
    if not isinstance(data, dict) or data.get("error") or data.get("errors"):
        return None
    for key in (*keys, "nodes", "items", "results", "data"):
        value = data.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            inner = strict_list(value, *keys)
            if inner is not None:
                return inner
    return None


def as_list(data: Any, *keys: str) -> list[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in (*keys, "nodes", "items", "results", "data"):
            value = data.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                inner = as_list(value, *keys)
                if inner:
                    return inner
    return []


def text_of(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for name in ("name", "title", "type"):
            if isinstance(value.get(name), str):
                return value[name]
    return None
