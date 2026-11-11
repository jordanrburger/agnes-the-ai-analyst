"""View model for the "Knowledge graph" section (what the graph learned from this file)
card on the Library file detail page (TEAG-237).

The repository (:meth:`src.repositories.graph_pg.GraphPgRepository.
file_graph_summary`) returns graph-shaped data: slug ids such as
``client:northwind``, snake_case attribute keys and edge types. This module
turns that into what a reader sees — names, labels and one sentence about
the file's extraction state — and holds no access logic of its own: every
row it is given was already filtered for the caller.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)

#: Attribute keys an ontology commonly uses for an entity's own name. When
#: THIS file states one, it beats the de-slugged id as the row's title.
_NAME_KEYS = ("name", "full_name", "title", "display_name")

#: Rows a type group shows before the rest fold behind "Show N more".
GROUP_VISIBLE_ROWS = 5

#: The SharePoint facts ledger's per-document statuses
#: (``connectors/sharepoint/facts_extraction.py``), said in plain words.
_LEDGER_STATE: dict[str, tuple[str, str]] = {
    # Said only to an admin, who sees every claim. Anyone else gets
    # `_EMPTY_FOR_READER`: their empty summary may be empty because audience
    # rules hid what was extracted, and the graph never says that something
    # exists that the reader cannot see (spec S1).
    "done": ("empty", "Extracted — nothing in this file matched what the knowledge graph looks for."),
    "batch-submitted": ("pending", "Extraction is in progress. Check back shortly."),
    "skipped-no-text": ("skipped", "Skipped — there is no readable text in this file."),
    "skipped-garbled-text": ("skipped", "Skipped — the text in this file couldn't be read reliably."),
    "skipped-too-large-tabular": ("skipped", "Skipped — this spreadsheet is too large to extract from."),
    "skipped-excluded": ("skipped", "Skipped — an admin keeps this folder out of the knowledge graph."),
    "failed": ("failed", "Extraction failed for this file."),
    # `_mark_retry` downgrades a `done` entry to one of these and the next
    # pass re-extracts it; after too many attempts it becomes `failed`.
    "ingest_refused": ("pending", "Extraction will be retried on the next run."),
    "no_claims": ("pending", "Extraction will be retried on the next run."),
}

_EMPTY_FOR_READER = "There's nothing from this file in the knowledge graph for you to see."

#: A `done` entry whose evidence landed on a byte-identical sibling file
#: (the loader collapses duplicate copies onto one winner and records it in
#: `claims_on_file_id`). The sibling is not named: the reader may not be
#: allowed to open it.
_DUPLICATE_MESSAGE = (
    "This file is an exact copy of another document, so what the knowledge graph "
    "learned from it is shown on that document instead."
)


def humanize_key(key: str) -> str:
    """``deal_size`` / ``client-of`` → ``Deal size`` / ``Client of``."""
    words = str(key or "").replace("_", " ").replace("-", " ").split()
    if not words:
        return ""
    text = " ".join(words)
    return text[0].upper() + text[1:]


_IRREGULAR_PLURALS = {"person": "people", "child": "children", "criterion": "criteria", "analysis": "analyses"}


def plural_label(type_name: str, n: int) -> str:
    """A type's label for a count of ``n`` — ``1 client``, ``2 people``,
    ``3 companies``. Ontology types are English nouns, so a small rule plus
    a few irregulars covers what an ontology names."""
    label = humanize_key(type_name).lower()
    if n == 1 or not label:
        return label
    head, _, last = label.rpartition(" ")
    if last in _IRREGULAR_PLURALS:
        last = _IRREGULAR_PLURALS[last]
    elif last.endswith("y") and len(last) > 1 and last[-2] not in "aeiou":
        last = last[:-1] + "ies"
    elif last.endswith(("s", "x", "ch", "sh")):
        last = last + "es"
    else:
        last = last + "s"
    return f"{head} {last}" if head else last


def humanize_slug(node_id: Any, node_type: str | None = None) -> str:
    """``client:northwind-trading`` → ``Northwind Trading``. Title case, since
    what a slug names is almost always a proper noun (a client, a person, an
    engagement). An opaque id with no ``<type>:`` prefix (a node whose alias
    the caller may not read) is returned unchanged rather than dressed up as
    a name."""
    value = str(node_id or "")
    if node_type is None and ":" in value:
        node_type = value.split(":", 1)[0]
    prefix = f"{node_type}:" if node_type else None
    if prefix and value.startswith(prefix):
        words = value[len(prefix) :].replace("_", " ").replace("-", " ").split()
        return " ".join(w[:1].upper() + w[1:] for w in words) or value
    return value


def format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ", ".join(format_value(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    if value is None:
        return "—"
    return str(value)


def _slug_title(ref: dict[str, Any]) -> str:
    """The de-slugged name, or ``Unnamed <type>`` when the caller may not read
    any alias and only the opaque node id came back — an id like
    ``f_8c1e2a`` means nothing to a reader."""
    raw = ref.get("display_name") or ref.get("id")
    title = humanize_slug(raw, ref.get("type"))
    if title == str(raw or "") and ":" not in title:
        return f"Unnamed {plural_label(ref.get('type') or 'item', 1)}"
    return title


def _node_title(node: dict[str, Any]) -> str:
    for attr in node.get("attrs") or []:
        if attr.get("key") in _NAME_KEYS and isinstance(attr.get("value"), str) and attr["value"].strip():
            return attr["value"].strip()
    return _slug_title(node)


def _ref_title(ref: dict[str, Any], titles: dict[str, str]) -> str:
    return titles.get(str(ref.get("id"))) or _slug_title(ref)


def build_view(summary: dict[str, Any], *, status: dict[str, Any]) -> dict[str, Any]:
    """The template's whole input: ``status`` (from :func:`extraction_status`)
    plus the rows, grouped by type, with names and labels resolved."""
    titles: dict[str, str] = {}
    groups: dict[str, list[dict[str, Any]]] = {}
    for node in summary.get("nodes") or []:
        title = _node_title(node)
        titles[node["id"]] = title
        all_attrs = [
            {
                "label": humanize_key(a["key"]),
                "is_name": a.get("key") in _NAME_KEYS,
                "value": format_value(a["value"]),
                "differs_elsewhere": bool(a.get("differs_elsewhere")),
                "elsewhere": [
                    {
                        "value": format_value(other.get("value")),
                        "documents": [
                            {
                                "name": d.get("name"),
                                "date": d.get("date"),
                                "url": (
                                    f"/library/{quote(str(d['collection_slug']), safe='')}"
                                    f"/f/{quote(str(d['file_id']), safe='')}"
                                )
                                if d.get("collection_slug") and d.get("file_id")
                                else d.get("source_url"),
                            }
                            for d in other.get("documents") or []
                        ],
                    }
                    for other in a.get("elsewhere") or []
                ],
            }
            for a in node.get("attrs") or []
        ]
        attrs = [a for a in all_attrs if not a["is_name"]]
        groups.setdefault(node.get("type") or "other", []).append(
            {
                "id": node["id"],
                "title": title,
                "attrs": attrs,
                # Name-like attributes become the title and leave `attrs`,
                # but a disagreement about the name must still be shown.
                "disagreements": [a for a in all_attrs if a["differs_elsewhere"]],
                "quotes": node.get("quotes") or [],
                "revealed": bool(node.get("revealed")),
            }
        )
    edges = [
        {
            "id": e["id"],
            "src": _ref_title(e["src"], titles),
            "label": humanize_key(e["type"]).lower(),
            "dst": _ref_title(e["dst"], titles),
            "quotes": e.get("quotes") or [],
            "revealed": bool(e.get("revealed")),
        }
        for e in summary.get("edges") or []
    ]
    type_counts = summary.get("type_counts") or {}
    return {
        "status": status,
        "total_nodes": int(summary.get("total_nodes") or 0),
        "total_edges": int(summary.get("total_edges") or 0),
        "type_counts": [{"type": t, "label": plural_label(t, n), "n": n} for t, n in type_counts.items()],
        "groups": [
            {
                "type": t,
                "label": humanize_key(plural_label(t, len(rows))),
                "count": len(rows),
                "rows": rows[:GROUP_VISIBLE_ROWS],
                "more": rows[GROUP_VISIBLE_ROWS:],
                "more_label": plural_label(t, len(rows) - GROUP_VISIBLE_ROWS),
            }
            for t, rows in (
                (t, sorted(rows, key=lambda r: (r["title"].casefold(), r["id"]))) for t, rows in groups.items()
            )
        ],
        "edges": edges,
        "limit_applied": bool(summary.get("limit_applied")),
        "shown_nodes": sum(len(rows) for rows in groups.values()),
        "shown_edges": len(edges),
    }


def extraction_status(*, collection_id: str, file_id: str, has_facts: bool, is_admin: bool) -> dict[str, Any] | None:
    """What happened when the graph looked at this file, or ``None`` when
    it never will: a file in an ordinary (uploaded) collection with no
    facts has nothing to report, so the card is not drawn at all rather
    than promising an extraction nobody is going to run.

    Reads only this file's entry from each feeding connection's ledger
    (:func:`connectors.sharepoint.state_store.get_doc_entry`). Fails soft:
    a ledger that cannot be read degrades to what the claims alone say.
    """
    entry: dict[str, Any] | None = None
    managed = False
    try:
        from connectors.sharepoint.state_store import get_doc_entry
        from src.collection_sources import connections_for_collection

        for connection in connections_for_collection(collection_id):
            managed = True
            if connection.get("source_type") != "sharepoint" or not connection.get("id"):
                continue
            entry = get_doc_entry("facts", connection["id"], file_id)
            if entry:
                break
    except Exception as exc:
        logger.warning("file graph card: extraction status unreadable for %s: %s", file_id, exc)

    at = (entry or {}).get("at")
    at_date = at[:10] if isinstance(at, str) and len(at) >= 10 else None
    if has_facts:
        return {"state": "extracted", "message": None, "at": at_date}
    if entry and entry.get("status") == "done" and entry.get("claims_on_file_id") not in (None, file_id):
        return {"state": "duplicate", "message": _DUPLICATE_MESSAGE, "at": at_date}
    if entry:
        state, message = _LEDGER_STATE.get(
            str(entry.get("status")), ("unknown", "The knowledge graph hasn't recorded anything from this file.")
        )
        if state == "empty" and not is_admin:
            message = _EMPTY_FOR_READER
        detail = entry.get("reason") if is_admin and state == "failed" else None
        return {"state": state, "message": message, "at": at_date, "detail": detail}
    if managed:
        return {"state": "not_yet", "message": "Not extracted yet.", "at": None}
    return None
