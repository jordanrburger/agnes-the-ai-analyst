from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import unquote

MAX_SCAN_BYTES = 262144
MIN_ID = 6
MAX_ID = 200

FREE_TEXT_KEYS = frozenset(
    {
        "name",
        "title",
        "description",
        "note",
        "notes",
        "summary",
        "text",
        "body",
        "content",
        "message",
        "prompt",
        "instructions",
        "comment",
        "reason",
        "label",
        "display_name",
        "docs",
    }
)

_EMAIL = re.compile(r"(?:mailto:)?[\w.+\-%]+@[\w\-]+(?:\.[\w\-]+)+")
_URL_HOST = re.compile(r"[a-zA-Z][a-zA-Z0-9+.\-]*://(?:[^/\s@?#]*@)?([^/\s:?#]+)")
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_TOKEN_SPLIT = re.compile(r"[\s\"'`<>()\[\]{},;|]+")
_EDGE_PUNCT = "\"'`.,;:!?()[]{}<>\\/ \t\r\n"


@dataclass(frozen=True)
class Value:
    kind: Literal["email", "host", "identifier", "uuid"]
    normalized: str


def _idna(domain: str) -> str:
    try:
        return domain.encode("idna").decode("ascii")
    except UnicodeError:
        return domain


def normalize(kind: str, raw: str) -> str:
    value = unquote(raw).strip().lower()
    if kind == "email":
        if value.startswith("mailto:"):
            value = value[len("mailto:") :]
        local, _, domain = value.rpartition("@")
        return f"{local}@{_idna(domain.rstrip('.'))}"
    if kind == "host":
        if "://" in value:
            value = value.split("://", 1)[1]
        value = value.split("/", 1)[0].rsplit("@", 1)[-1]
        if value.count(":") == 1:
            value = value.split(":", 1)[0]
        value = _idna(value.rstrip("."))
        if value.startswith("www."):
            value = value[4:]
        return value
    if kind == "uuid":
        return value
    return value.strip(_EDGE_PUNCT)


def value_hash(v: Value) -> bytes:
    return hashlib.sha256(f"{v.kind}:{v.normalized}".encode()).digest()[:8]


def extract_from_text(text: str) -> set[Value]:
    text = text[:MAX_SCAN_BYTES]
    found: set[Value] = set()
    for m in _EMAIL.finditer(text):
        found.add(Value("email", normalize("email", m.group(0))))
    for m in _URL_HOST.finditer(text):
        host = normalize("host", m.group(1))
        if host:
            found.add(Value("host", host))
    for m in _UUID.finditer(text):
        found.add(Value("uuid", normalize("uuid", m.group(0))))
    for token in _TOKEN_SPLIT.split(text):
        ident = normalize("identifier", token)
        if MIN_ID <= len(ident) <= MAX_ID:
            found.add(Value("identifier", ident))
    return found


def _walk(node: Any, key: str | None, out: set[Value]) -> None:
    if isinstance(node, str):
        if key is None or key.lower() not in FREE_TEXT_KEYS:
            out |= extract_from_text(node)
    elif isinstance(node, dict):
        for k, v in node.items():
            _walk(v, str(k), out)
    elif isinstance(node, (list, tuple)):
        for v in node:
            _walk(v, key, out)


def extract_from_request(path_params: dict[str, str], query: list[tuple[str, str]], body: Any) -> set[Value]:
    out: set[Value] = set()
    for k, v in path_params.items():
        _walk(v, k, out)
    for k, v in query:
        _walk(v, k, out)
    _walk(body, None, out)
    return out
