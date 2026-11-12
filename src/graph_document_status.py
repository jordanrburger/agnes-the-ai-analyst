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


def statuses_for_batch(documents: Iterable[Mapping[str, Any]], nodes: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    names = attributes()
    node_list = list(nodes)
    out: dict[str, str] = {}
    for doc in documents:
        doc_id = doc.get("doc_id")
        if not isinstance(doc_id, str) or not doc_id:
            continue
        status = clean(doc.get("status")) or _own_node_status(doc_id, node_list, names)
        if status:
            out[doc_id] = status
    for node in node_list:
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id.startswith(DOCUMENT_NODE_PREFIX):
            continue
        doc_id = node_id[len(DOCUMENT_NODE_PREFIX) :]
        if doc_id and doc_id not in out:
            status = _own_node_status(doc_id, node_list, names)
            if status:
                out[doc_id] = status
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
