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

_EMAIL_LOCAL_CHAR = re.compile(r"[\w.+\-%]")
_EMAIL_DOMAIN = re.compile(r"[\w\-]+(?:\.[\w\-]+)+")
_SCHEME_CHAR = re.compile(r"[a-zA-Z0-9+.\-]")
_SCHEME_LETTER = re.compile(r"[a-zA-Z]")
_URL_TAIL = re.compile(r"(?:[^/\s@?#]*@)?([^/\s:?#]+)")
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_TOKEN_SPLIT = re.compile(r"[\s=*&#?,;()\[\]{}<>\"'`|]+")
_TOKEN_CHARS = re.compile(r"[A-Za-z0-9_.\-:/]+")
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
    value = raw.strip().lower()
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


def _bounded(text: str) -> str:
    return text.encode("utf-8", "ignore")[:MAX_SCAN_BYTES].decode("utf-8", "ignore")


def _add_host(found: set[Value], host: str) -> None:
    if not host:
        return
    found.add(Value("host", host))
    if MIN_ID <= len(host) <= MAX_ID:
        found.add(Value("identifier", host))


def _emails(text: str) -> list[str]:
    emails: list[str] = []
    end = 0
    at = text.find("@")
    while at != -1:
        start = at
        while start > end and _EMAIL_LOCAL_CHAR.match(text, start - 1):
            start -= 1
        domain = _EMAIL_DOMAIN.match(text, at + 1) if start < at else None
        if domain:
            emails.append(text[start : domain.end()])
            end = domain.end()
        at = text.find("@", at + 1)
    return emails


def _url_hosts(text: str) -> list[str]:
    hosts: list[str] = []
    end = 0
    sep = text.find("://")
    while sep != -1:
        start = sep
        while start > end and _SCHEME_CHAR.match(text, start - 1):
            start -= 1
        tail = _URL_TAIL.match(text, sep + 3) if _SCHEME_LETTER.search(text, start, sep) else None
        if tail:
            hosts.append(tail.group(1))
            end = tail.end()
        sep = text.find("://", sep + 1)
    return hosts


def extract_from_text(text: str) -> set[Value]:
    text = unquote(_bounded(text))
    found: set[Value] = set()
    for raw in _emails(text):
        email = normalize("email", raw)
        found.add(Value("email", email))
        _add_host(found, email.rpartition("@")[2])
    for host in _url_hosts(text):
        _add_host(found, normalize("host", host))
    for m in _UUID.finditer(text):
        found.add(Value("uuid", normalize("uuid", m.group(0))))
    for token in _TOKEN_SPLIT.split(text):
        ident = normalize("identifier", token)
        if MIN_ID <= len(ident) <= MAX_ID and _TOKEN_CHARS.fullmatch(ident) and any(not c.isalpha() for c in ident):
            found.add(Value("identifier", ident))
    return found


def _walk(node: Any, key: str | None, out: set[Value], *, body: bool) -> None:
    if isinstance(node, str):
        if not (body and key is not None and key.lower() in FREE_TEXT_KEYS):
            out |= extract_from_text(node)
    elif isinstance(node, dict):
        for k, v in node.items():
            _walk(v, str(k), out, body=body)
    elif isinstance(node, (list, tuple)):
        for v in node:
            _walk(v, key, out, body=body)


def extract_from_request(path_params: dict[str, str], query: list[tuple[str, str]], body: Any) -> set[Value]:
    out: set[Value] = set()
    for k, v in path_params.items():
        _walk(v, k, out, body=False)
    for k, v in query:
        _walk(v, k, out, body=False)
    _walk(body, None, out, body=True)
    return out
