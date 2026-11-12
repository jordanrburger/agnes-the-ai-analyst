from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from app.instance_config import get_value
from src.sharepoint_access.scope import Sql

DEFAULT_ATTRIBUTES = ("document_status", "doc_status", "status")
DEFAULT_PROVISIONAL = ("draft", "proposed", "superseded")
DOCUMENT_NODE_PREFIX = "document:"
MAX_STATUS_CHARS = 64
_WORD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,39}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("graph_document_status"))


def _words(raw: Any, default: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        return default
    words = tuple(dict.fromkeys(str(item).strip().lower() for item in raw if isinstance(item, str)))
    kept = tuple(word for word in words if _WORD.match(word))
    return kept or default


def attributes() -> tuple[str, ...]:
    return _words(get_value("graph", "document_status_attributes", default=None), DEFAULT_ATTRIBUTES)


def provisional_values() -> tuple[str, ...]:
    return _words(get_value("graph", "provisional_document_statuses", default=None), DEFAULT_PROVISIONAL)


def clean(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(_CONTROL.sub(" ", value).split())
    return text[:MAX_STATUS_CHARS] or None


def is_provisional(status: str | None, values: Iterable[str] | None = None) -> bool:
    if not status:
        return False
    words = tuple(values) if values is not None else provisional_values()
    pattern = r"\b(" + "|".join(re.escape(word) for word in words) + r")\b"
    return re.search(pattern, status, re.IGNORECASE) is not None


ROUTES = ("source", "node", "status_line", "heading", "filename")
OPENING_LINES = 15
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_TOKEN = re.compile(r"[^0-9A-Za-z]+")
Found = tuple[str, str]


def routes() -> tuple[str, ...]:
    configured = _words(get_value("graph", "document_status_routes", default=None), ROUTES)
    return tuple(route for route in ROUTES if route in configured) or ROUTES


def _labels(names: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(name.replace("_", " ") for name in (*names, "status")))


def _provisional_word(text: str, values: tuple[str, ...]) -> str | None:
    for word in values:
        if re.search(r"\b" + re.escape(word) + r"\b", text, re.IGNORECASE):
            return word
    return None


def status_from_text(text: str | None, filename: str | None) -> Found | None:
    names, values, allowed = attributes(), provisional_values(), routes()
    lines = [line for line in (text or "").splitlines() if line.strip()][:OPENING_LINES]
    if "status_line" in allowed:
        label = "|".join(re.escape(item) for item in _labels(names))
        status_line = re.compile(r"^[\s>*_\-|]*(?:" + label + r")[\s*_]*[:：][\s*_]*(.+)$", re.IGNORECASE)
        for line in lines:
            found = status_line.match(line)
            status = clean(found.group(1).strip(" *_|")) if found else None
            if status:
                return status, "status_line"
    heading = next((m.group(1) for m in map(_HEADING.match, lines) if m), None)
    word = _provisional_word(heading, values) if heading and "heading" in allowed else None
    if word:
        return word, "heading"
    stem = (filename or "").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    tokens = {token.lower() for token in _TOKEN.split(stem) if token}
    word = next((w for w in values if w in tokens), None) if "filename" in allowed else None
    return (word, "filename") if word else None


def _own_node_status(doc_id: str, nodes: Iterable[Mapping[str, Any]], names: tuple[str, ...]) -> str | None:
    own = DOCUMENT_NODE_PREFIX + doc_id
    found: set[str] = set()
    for node in nodes:
        if node.get("id") != own:
            continue
        evidence = node.get("evidence") or []
        if not any(isinstance(ev, Mapping) and ev.get("doc_id") == doc_id for ev in evidence):
            continue
        node_attrs = node.get("attrs") or {}
        if not isinstance(node_attrs, Mapping):
            continue
        for name in names:
            status = clean(node_attrs.get(name))
            if status:
                found.add(status)
                break
    return found.pop() if len(found) == 1 else None


def statuses_for_batch(documents: Iterable[Mapping[str, Any]], nodes: Iterable[Mapping[str, Any]]) -> dict[str, Found]:
    names, allowed = attributes(), routes()
    doc_list, node_list = list(documents), list(nodes)
    out: dict[str, Found] = {}
    for doc in doc_list if "source" in allowed else ():
        doc_id, status = doc.get("doc_id"), clean(doc.get("status"))
        if isinstance(doc_id, str) and doc_id and status:
            out[doc_id] = (status, "source")
    if "node" not in allowed:
        return out
    candidates = {str(doc.get("doc_id") or "") for doc in doc_list}
    for node in node_list:
        node_id = node.get("id")
        if isinstance(node_id, str) and node_id.startswith(DOCUMENT_NODE_PREFIX):
            candidates.add(node_id[len(DOCUMENT_NODE_PREFIX) :])
    for doc_id in sorted(candidates - set(out) - {""}):
        status = _own_node_status(doc_id, node_list, names)
        if status:
            out[doc_id] = (status, "node")
    return out


def provisional_sql(alias: str) -> Sql:
    if not enabled():
        return Sql("FALSE")
    words = provisional_values()
    pattern = r"\m(" + "|".join(re.escape(word) for word in words) + r")\M"
    return Sql(
        f"({alias}.document_status IS NOT NULL AND {alias}.document_status ~* :doc_status_provisional)",
        {"doc_status_provisional": pattern},
    )


def claim_fields(status: str | None) -> dict[str, Any]:
    if not status or not enabled():
        return {}
    return {"document_status": status, "provisional": is_provisional(status)}
