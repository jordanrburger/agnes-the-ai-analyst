from __future__ import annotations

import asyncio
import html
import json
import os
import re
from pathlib import Path
from typing import Any

from app.main import app as agnes

SCENARIO_FILE = os.environ.get("AGNES_VERIFY_SCENARIO_FILE", "")
STATUS_PATH = "/__sandbox/scenario"
DOCUMENT_SKIP = ("/api/", "/static/", "/assets/", "/auth/", "/p/", "/__sandbox/")
MAX_DELAY_MS = 120_000
BADGE_STYLE = (
    "position:fixed;top:6px;left:50%;transform:translateX(-50%);z-index:2147483647;"
    "pointer-events:none;max-width:70vw;padding:3px 10px;border-radius:999px;"
    "font:600 11px/1.4 system-ui,sans-serif;color:#1f2937;background:#fde68a;"
    "box-shadow:0 1px 3px rgba(0,0,0,.25);white-space:nowrap;overflow:hidden;text-overflow:ellipsis"
)

_cache: dict[str, Any] = {"mtime": None, "scenario": None}


def load_scenario() -> dict[str, Any] | None:
    if not SCENARIO_FILE:
        return None
    path = Path(SCENARIO_FILE)
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        _cache.update(mtime=None, scenario=None)
        return None
    if _cache["mtime"] == mtime:
        return _cache["scenario"]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        scenario = raw if isinstance(raw, dict) else {"name": "unreadable scenario file", "rules": []}
    except (OSError, ValueError):
        scenario = {"name": "unreadable scenario file", "rules": []}
    _cache.update(mtime=mtime, scenario=scenario)
    return scenario


def rule_matches(rule: dict[str, Any], method: str, path: str) -> bool:
    wanted = str(rule.get("method", "GET")).upper()
    if wanted not in ("*", method):
        return False
    target = str(rule.get("path", ""))
    how = rule.get("match", "exact")
    if how == "prefix":
        return path.startswith(target)
    if how == "regex":
        try:
            return re.fullmatch(target, path) is not None
        except re.error:
            return False
    return path == target


def first_rule(scenario: dict[str, Any], method: str, path: str) -> dict[str, Any] | None:
    rules = scenario.get("rules")
    if not isinstance(rules, list):
        return None
    return next((r for r in rules if isinstance(r, dict) and rule_matches(r, method, path)), None)


def badge_text(scenario: dict[str, Any]) -> str:
    notes = [str(n) for n in scenario.get("simulated", []) if isinstance(n, str) and n.strip()]
    name = str(scenario.get("name", "")).strip()
    has_rules = bool(scenario.get("rules"))
    parts = ([f"scenario {name}"] if name and has_rules else []) + notes
    return "Simulated: " + "; ".join(parts) if parts else ""


async def send_json(send: Any, status: int, body: Any) -> None:
    payload = json.dumps(body).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode()),
                (b"x-agnes-sandbox", b"simulated"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


def wants_document(scope: dict[str, Any]) -> bool:
    if scope.get("method") != "GET" or str(scope.get("path", "")).startswith(DOCUMENT_SKIP):
        return False
    accept = next((v for k, v in scope.get("headers", []) if k == b"accept"), b"")
    return b"text/html" in accept


async def with_badge(scope: dict[str, Any], receive: Any, send: Any, text: str) -> None:
    plain = dict(scope)
    plain["headers"] = [(k, v) for k, v in scope.get("headers", []) if k != b"accept-encoding"]
    start: dict[str, Any] = {}
    chunks: list[bytes] = []

    async def capture(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            start.update(message)
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await agnes(plain, receive, capture)
    body = b"".join(chunks)
    headers = list(start.get("headers", []))
    content_type = next((v for k, v in headers if k.lower() == b"content-type"), b"")
    if content_type.startswith(b"text/html") and b"</body>" in body:
        badge = f'<div data-agnes-sandbox-badge style="{BADGE_STYLE}">{html.escape(text)}</div>'.encode()
        body = body.replace(b"</body>", badge + b"</body>", 1)
        headers = [(k, v) for k, v in headers if k.lower() != b"content-length"]
        headers.append((b"content-length", str(len(body)).encode()))
    await send({"type": "http.response.start", "status": start.get("status", 200), "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
    if scope["type"] != "http":
        await agnes(scope, receive, send)
        return
    scenario = load_scenario()
    path = str(scope.get("path", ""))
    if path == STATUS_PATH:
        await send_json(send, 200, scenario or {"name": "", "rules": [], "simulated": []})
        return
    if scenario is None:
        await agnes(scope, receive, send)
        return
    rule = first_rule(scenario, str(scope.get("method", "GET")).upper(), path)
    if rule is not None:
        delay = rule.get("delay_ms")
        if isinstance(delay, (int, float)) and delay > 0:
            await asyncio.sleep(min(delay, MAX_DELAY_MS) / 1000)
        if "status" in rule or "json" in rule:
            status = rule.get("status", 200)
            await send_json(send, status if isinstance(status, int) else 200, rule.get("json", {}))
            return
    text = badge_text(scenario)
    if text and wants_document(scope):
        await with_badge(scope, receive, send, text)
        return
    await agnes(scope, receive, send)
