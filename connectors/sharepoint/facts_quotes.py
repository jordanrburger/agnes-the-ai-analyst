from __future__ import annotations

import json
import re

_LEADING_TABLE_HEADING_BLOCKQUOTE_MARKS = re.compile(r"^\s*[|#>][|#>\s]*")

UNMEANINGFUL_QUOTE_REASON = (
    "too fragmentary to count as evidence: a quote must be at least two characters and start "
    "with a letter or digit, so quote from the start of a word or table cell"
)


def node_key(fact: dict) -> str:
    try:
        return json.dumps(fact, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(fact)


def fact_identity(fact: dict) -> str:
    if "src" in fact and "dst" in fact:
        return json.dumps(["edge", fact.get("src"), fact.get("type"), fact.get("dst")], default=str)
    if fact.get("id"):
        return json.dumps(["node", fact.get("id")], default=str)
    return node_key(fact)


def _attrs_conflict(attrs: object, other_attrs: object) -> bool:
    if not isinstance(attrs, dict) or not isinstance(other_attrs, dict):
        return False
    return any(key in attrs and attrs[key] != value for key, value in other_attrs.items())


def merged_fact(first: dict, other: dict) -> dict:
    evidence = first.get("evidence")
    extra = other.get("evidence")
    attrs = first.get("attrs")
    other_attrs = other.get("attrs")
    combined = dict(first)
    if isinstance(evidence, list) and isinstance(extra, list):
        quotes = {entry.get("quote") for entry in evidence if isinstance(entry, dict)}
        added = [entry for entry in extra if not (isinstance(entry, dict) and entry.get("quote") in quotes)]
        if _attrs_conflict(attrs, other_attrs):
            added = [
                {**entry, "attrs": other_attrs} if isinstance(entry, dict) and "attrs" not in entry else entry
                for entry in added
            ]
        combined["evidence"] = evidence + added
    if isinstance(attrs, dict) and isinstance(other_attrs, dict):
        combined["attrs"] = {**other_attrs, **attrs}
    return combined


def trim_quote_markup(quote: str) -> str:
    return _LEADING_TABLE_HEADING_BLOCKQUOTE_MARKS.sub("", quote)


def trim_evidence_quote_markup(fact: dict) -> None:
    evidence = fact.get("evidence")
    if not isinstance(evidence, list):
        return
    for entry in evidence:
        if isinstance(entry, dict) and isinstance(entry.get("quote"), str):
            entry["quote"] = trim_quote_markup(entry["quote"])


def retry_listing_entry(fact: dict, quote: str) -> str:
    entry = f"- {node_key(fact)[:200]}\n  failing quote: {quote[:120]!r}"
    if _fails_meaningfulness(fact, quote):
        entry += f"\n  reason: {UNMEANINGFUL_QUOTE_REASON}"
    return entry


def _fails_meaningfulness(fact: dict, quote: str) -> bool:
    from src.repositories.graph_pg import _is_meaningful_quote

    evidence = fact.get("evidence")
    if not isinstance(evidence, list) or not quote or _is_meaningful_quote(quote):
        return False
    return any(isinstance(entry, dict) and entry.get("quote") == quote for entry in evidence)


def quote_length_bucket(length: int, edges: tuple[int, ...]) -> str:
    for edge in edges:
        if length <= edge:
            return f"<={edge}"
    return f">{edges[-1]}"


def empty_quote_stats() -> dict:
    return {"count": 0, "chars": 0, "max": 0, "buckets": {}}
