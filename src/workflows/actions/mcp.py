from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Any

CALL_TIMEOUT_SECONDS = 60


class NotSent(Exception):
    pass


class UpstreamError(RuntimeError):
    pass


@dataclass(frozen=True)
class McpReply:
    data: Any
    text: str
    is_error: bool
    error_text: str | None
    digest: str


def _call(source: dict[str, Any], tool: str, arguments: dict[str, Any], subject_user_id: str | None) -> Any:
    from connectors.mcp.client import call_tool

    return call_tool(source, tool, arguments, caller_user_id=subject_user_id)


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
    source: dict[str, Any], tool: str, arguments: dict[str, Any], *, subject_user_id: str | None
) -> McpReply:
    from connectors.mcp.client import PerUserCredentialUnavailable, ReaderCredentialRequired

    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(_call, source, tool, arguments, subject_user_id)
    failure: str | None = None
    not_sent = False
    timed_out = False
    result: Any = None
    try:
        result = future.result(timeout=CALL_TIMEOUT_SECONDS)
    except (PerUserCredentialUnavailable, ReaderCredentialRequired):
        not_sent = True
    except FutureTimeout:
        timed_out = True
    except Exception as exc:  # noqa: BLE001
        failure = _diagnosis(exc)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if not_sent:
        raise NotSent(f"no usable credential for {source.get('name') or source.get('id')}")
    if timed_out:
        raise TimeoutError(f"{tool} did not answer within {CALL_TIMEOUT_SECONDS} seconds")
    if failure is not None:
        raise UpstreamError(f"the connected source failed: {failure}")
    text = getattr(result, "text", "") or ""
    data = getattr(result, "data", None)
    body = json.dumps(data, sort_keys=True, default=str) if data is not None else text
    return McpReply(
        data=data,
        text=text,
        is_error=bool(getattr(result, "is_error", False)),
        error_text=getattr(result, "error_text", None),
        digest="sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest(),
    )


def first_value(item: Any, *names: str) -> Any:
    if not isinstance(item, dict):
        return None
    for name in names:
        if item.get(name) not in (None, ""):
            return item[name]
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
