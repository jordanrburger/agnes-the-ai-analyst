from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

SITE_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}\.atlassian\.net$"
PROJECT_KEY_PATTERN = r"^[A-Z][A-Z0-9_]{1,19}$"
ISSUE_KEY_PATTERN = r"^[A-Z][A-Z0-9_]{1,19}-[0-9]{1,10}$"
ISSUE_CREATED = "issue_created"
ISSUE_CREATED_EVENT = "jira:issue_created"

MAX_AGE_MS = 24 * 3600 * 1000
MAX_FUTURE_MS = 5 * 60 * 1000
MAX_DESCRIPTION_BYTES = 8 * 1024
MAX_SUMMARY_CHARS = 500
MAX_ISSUE_TYPE_CHARS = 100
MAX_REPORTER_CHARS = 200
MAX_CREATED_CHARS = 40
MAX_VALUE_DEPTH = 64
MAX_VALUE_NODES = 50_000
MAX_ADF_NODES = 5000
MAX_ADF_DEPTH = 30
TRUNCATION_MARKER = "\n[truncated]"

_SITE = re.compile(SITE_PATTERN)
_PROJECT = re.compile(PROJECT_KEY_PATTERN)
_ISSUE_KEY = re.compile(ISSUE_KEY_PATTERN)
_ISSUE_ID = re.compile(r"^[0-9]{1,20}$")
_BLOCK_NODES = frozenset({"paragraph", "heading", "listItem", "codeBlock", "blockquote", "tableRow", "rule"})


class BadSignature(Exception):
    pass


class StaleTimestamp(Exception):
    pass


class InvalidEvent(Exception):
    pass


@dataclass(frozen=True)
class IssueFacts:
    event: str
    issue_id: str | None
    issue_key: str | None
    project_key: str | None
    site: str | None


def site_valid(value: Any) -> bool:
    return isinstance(value, str) and _SITE.fullmatch(value) is not None


def project_valid(value: Any) -> bool:
    return isinstance(value, str) and _PROJECT.fullmatch(value) is not None


def verify_signature(secret: str, headers: Mapping[str, str], body: bytes) -> None:
    lowered = {str(k).lower(): str(v) for k, v in headers.items()}
    provided = (lowered.get("x-hub-signature-256") or lowered.get("x-hub-signature") or "").strip()
    if not provided.lower().startswith("sha256="):
        raise BadSignature
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    candidate = provided[len("sha256=") :].strip().lower()
    if not hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8")):
        raise BadSignature


def parse_body(body: bytes) -> dict[str, Any]:
    if not body.strip():
        raise InvalidEvent("body is empty")
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise InvalidEvent("body is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise InvalidEvent("body must be a JSON object")
    return payload


def check_timestamp(payload: Mapping[str, Any], *, now: float | None = None) -> None:
    stamp = payload.get("timestamp")
    if isinstance(stamp, bool) or not isinstance(stamp, int):
        raise StaleTimestamp
    now_ms = int((time.time() if now is None else now) * 1000)
    if stamp < now_ms - MAX_AGE_MS or stamp > now_ms + MAX_FUTURE_MS:
        raise StaleTimestamp


def _encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def value_problem(payload: Any) -> str | None:
    stack: list[tuple[Any, int]] = [(payload, 1)]
    nodes = 0
    while stack:
        value, depth = stack.pop()
        nodes += 1
        if depth > MAX_VALUE_DEPTH:
            return f"nesting deeper than {MAX_VALUE_DEPTH} levels"
        if nodes > MAX_VALUE_NODES:
            return f"more than {MAX_VALUE_NODES} values"
        if isinstance(value, float) and not math.isfinite(value):
            return "a number that is not finite"
        if isinstance(value, str):
            if "\x00" in value:
                return "text with a null character"
            if not _encodable(value):
                return "text that is not valid Unicode"
        elif isinstance(value, dict):
            for key, item in value.items():
                if "\x00" in key:
                    return "a key with a null character"
                if not _encodable(key):
                    return "a key that is not valid Unicode"
                stack.append((item, depth + 1))
        elif isinstance(value, list):
            stack.extend((item, depth + 1) for item in value)
    return None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def facts(payload: Mapping[str, Any]) -> IssueFacts:
    event = payload.get("webhookEvent")
    if not isinstance(event, str) or not 1 <= len(event) <= 100:
        raise InvalidEvent("webhookEvent is missing")
    if event != ISSUE_CREATED_EVENT:
        return IssueFacts(event, None, None, None, None)
    issue = _dict(payload.get("issue"))
    issue_id = issue.get("id")
    issue_key = issue.get("key")
    project_key = _dict(_dict(issue.get("fields")).get("project")).get("key")
    if not isinstance(issue_id, str) or _ISSUE_ID.fullmatch(issue_id) is None:
        raise InvalidEvent("issue.id is missing or not a number")
    if not isinstance(issue_key, str) or _ISSUE_KEY.fullmatch(issue_key) is None:
        raise InvalidEvent("issue.key is missing or malformed")
    if not project_valid(project_key):
        raise InvalidEvent("issue.fields.project.key is missing or malformed")
    return IssueFacts(event, issue_id, issue_key, project_key, _self_host(issue.get("self")))


def _self_host(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 2048:
        raise InvalidEvent("issue.self is missing")
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise InvalidEvent("issue.self is not a URL") from exc
    if parts.scheme != "https" or not host or port is not None or parts.username or parts.password:
        raise InvalidEvent("issue.self is not an https URL")
    return host.lower()


def _adf_text(node: Any) -> str:
    out: list[str] = []
    seen = 0
    stack: list[tuple[Any, int]] = [(node, 0)]
    while stack and seen < MAX_ADF_NODES:
        current, depth = stack.pop()
        seen += 1
        if isinstance(current, str):
            out.append(current)
            continue
        if not isinstance(current, dict) or depth > MAX_ADF_DEPTH:
            continue
        kind = current.get("type")
        if not isinstance(kind, str):
            kind = None
        if kind == "text" and isinstance(current.get("text"), str):
            out.append(current["text"])
            continue
        if kind == "hardBreak":
            out.append("\n")
            continue
        if kind in _BLOCK_NODES:
            stack.append(("\n", depth + 1))
        children = current.get("content")
        if isinstance(children, list):
            stack.extend((child, depth + 1) for child in reversed(children))
    return "".join(out)


def _bounded(value: Any, limit: int) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _description(value: Any) -> str:
    if isinstance(value, str):
        text = value
    elif isinstance(value, dict):
        text = _adf_text(value)
    else:
        return ""
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    raw = text.encode("utf-8")
    if len(raw) <= MAX_DESCRIPTION_BYTES:
        return text
    room = MAX_DESCRIPTION_BYTES - len(TRUNCATION_MARKER.encode("utf-8"))
    return raw[:room].decode("utf-8", "ignore") + TRUNCATION_MARKER


def projection(payload: Mapping[str, Any], event: IssueFacts) -> dict[str, Any]:
    try:
        return _projection(payload, event)
    except (TypeError, ValueError, AttributeError, RecursionError) as exc:
        raise InvalidEvent("the issue could not be read") from exc


def _projection(payload: Mapping[str, Any], event: IssueFacts) -> dict[str, Any]:
    fields = _dict(_dict(payload.get("issue")).get("fields"))
    return {
        "source": "jira",
        "event": ISSUE_CREATED,
        "site": event.site,
        "issue_id": event.issue_id,
        "issue_key": event.issue_key,
        "project_key": event.project_key,
        "issue_type": _bounded(_dict(fields.get("issuetype")).get("name"), MAX_ISSUE_TYPE_CHARS),
        "summary": _bounded(fields.get("summary"), MAX_SUMMARY_CHARS),
        "description": _description(fields.get("description")),
        "reporter": _bounded(_dict(fields.get("reporter")).get("displayName"), MAX_REPORTER_CHARS),
        "created": _bounded(fields.get("created"), MAX_CREATED_CHARS),
        "url": f"https://{event.site}/browse/{event.issue_key}",
    }


def declared_event(definition: Mapping[str, Any] | None) -> dict[str, Any] | None:
    trigger = (definition or {}).get("trigger")
    if not isinstance(trigger, dict):
        return None
    event = trigger.get("event")
    if isinstance(event, dict) and event.get("jira") == ISSUE_CREATED:
        return event
    return None


def matches(declared: Mapping[str, Any], event: IssueFacts) -> bool:
    return (
        event.event == ISSUE_CREATED_EVENT
        and declared.get("site") == event.site
        and declared.get("project") == event.project_key
    )


KEY_PREFIX = "jira:"


def identity(declared: Mapping[str, Any], event: IssueFacts) -> str:
    return f"{KEY_PREFIX}{declared['site']}:{event.issue_id}"


def started_by_jira(trigger_kind: Any, trigger_key: Any) -> bool:
    return trigger_kind == "webhook" and isinstance(trigger_key, str) and trigger_key.startswith(KEY_PREFIX)
