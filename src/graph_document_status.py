from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from app.instance_config import get_value
from src.sharepoint_access.scope import Sql

DEFAULT_ATTRIBUTES = ("document_status", "doc_status", "status")
DEFAULT_PROVISIONAL = ("draft", "proposed", "superseded")
DOCUMENT_NODE_PREFIX = "document:"
MAX_STATUS_CHARS = 64
ROUTES = ("source", "node", "status_line", "heading", "filename")
OPENING_LINES = 15
_WORD = re.compile(r"^[^\W_][\w -]{0,39}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_EDGE = r"[\s!-/:-@\[-`{-~]"
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+)$")
_TOKEN = re.compile(r"[\W_]+")
Found = tuple[str, str]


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


def routes() -> tuple[str, ...]:
    configured = _words(get_value("graph", "document_status_routes", default=None), ROUTES)
    return tuple(route for route in ROUTES if route in configured) or ROUTES


def clean(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(_CONTROL.sub(" ", value).split())
    return text[:MAX_STATUS_CHARS] or None


def _alternatives(words: Iterable[str]) -> str:
    return "|".join(re.escape(word) for word in words)


def _provisional_word(text: str | None, values: tuple[str, ...]) -> str | None:
    for word in values:
        if text and re.search(f"(?:^|{_EDGE})(?:{re.escape(word)})(?=$|{_EDGE})", text, re.IGNORECASE):
            return word
    return None


def is_provisional(status: str | None, values: Iterable[str] | None = None) -> bool:
    return _provisional_word(status, tuple(values) if values is not None else provisional_values()) is not None


def _labels(names: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(name.replace("_", " ") for name in (*names, "status")))


def status_from_text(text: str | None, filename: str | None) -> Found | None:
    names, values, allowed = attributes(), provisional_values(), routes()
    lines = [line for line in (text or "").splitlines() if line.strip()][:OPENING_LINES]
    if "status_line" in allowed:
        label = _alternatives(_labels(names))
        status_line = re.compile(r"^[\s>*_\-|]*(?:" + label + r")[\s*_]*[:：][\s*_]*(.+)$", re.IGNORECASE)
        for line in lines:
            found = status_line.match(line)
            status = clean(found.group(1).strip(" *_|")) if found else None
            if status:
                return status, "status_line"
    heading = next((m.group(1).rstrip().rstrip("#").rstrip() for m in map(_HEADING.match, lines) if m), None)
    word = _provisional_word(heading, values) if "heading" in allowed else None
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


def source_statuses(documents: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str], str]:
    if "source" not in routes():
        return {}
    out: dict[tuple[str, str], str] = {}
    for doc in documents:
        corpus_id, doc_id, status = doc.get("corpus_id"), doc.get("doc_id"), clean(doc.get("status"))
        if isinstance(corpus_id, str) and isinstance(doc_id, str) and status:
            out[(corpus_id, doc_id)] = status
    return out


def node_statuses(documents: Iterable[Mapping[str, Any]], nodes: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    if "node" not in routes():
        return {}
    names, node_list = attributes(), list(nodes)
    candidates = {str(doc.get("doc_id") or "") for doc in documents}
    for node in node_list:
        node_id = node.get("id")
        if isinstance(node_id, str) and node_id.startswith(DOCUMENT_NODE_PREFIX):
            candidates.add(node_id[len(DOCUMENT_NODE_PREFIX) :])
    found = {doc_id: _own_node_status(doc_id, node_list, names) for doc_id in sorted(candidates - {""})}
    return {doc_id: status for doc_id, status in found.items() if status}


def decide(source: str | None, node: str | None, opening: Callable[[], tuple[str, str | None]]) -> Found | None:
    if source:
        return source, "source"
    if node:
        return node, "node"
    return status_from_text(*opening())


def provisional_sql(alias: str) -> Sql:
    if not enabled():
        return Sql("FALSE")
    pattern = f"(^|[[:space:][:punct:]])({_alternatives(provisional_values())})($|[[:space:][:punct:]])"
    return Sql(
        f"({alias}.document_status IS NOT NULL AND {alias}.document_status ~* :doc_status_provisional)",
        {"doc_status_provisional": pattern},
    )


def claim_fields(status: str | None) -> dict[str, Any]:
    if not status or not enabled():
        return {}
    return {"document_status": status, "provisional": is_provisional(status)}


class FileStatuses:
    def __init__(
        self,
        documents: Iterable[Mapping[str, Any]],
        nodes: Iterable[Mapping[str, Any]],
        declared: set[tuple[str, str]],
    ) -> None:
        doc_list = list(documents)
        self.sources = source_statuses(doc_list)
        self.nodes = node_statuses(doc_list, nodes)
        self.declared = declared
        self.found: dict[str, Found | None] = {}
        self.declared_files: set[str] = set()

    def status(
        self, doc_id: str | None, file_id: str, corpus_id: str, chunks: list[str], filename: str | None
    ) -> str | None:
        if (corpus_id, doc_id) in self.declared:
            self.declared_files.add(file_id)
        if file_id not in self.found:
            source, node = self.sources.get((corpus_id, doc_id or "")), self.nodes.get(doc_id or "")
            self.found[file_id] = decide(source, node, lambda: ("\n".join(chunks), filename))
        found = self.found[file_id]
        return found[0] if found else None

    def route_counts(self) -> dict[str, int]:
        return dict(Counter(found[1] for found in self.found.values() if found))

    def settled(self) -> list[dict[str, Any]]:
        return [
            {"file_id": file_id, "status": found[0] if found else None}
            for file_id, found in self.found.items()
            if found or file_id in self.declared_files
        ]
