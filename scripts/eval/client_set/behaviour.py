from __future__ import annotations

from collections import Counter
from statistics import mean, median
from typing import Any

from app.chat.sources import _document_needles
from scripts.eval.client_set.spec import Check, QuestionSet
from scripts.eval.tool_chain import bare_name

ALL = "all"
_COLUMNS = (
    ("right_tool", "Right tool", mean, ".0%"),
    ("cited", "Expected docs cited", mean, ".0%"),
    ("unverified", "Unverified sources", sum, ""),
    ("calls", "Tool calls", median, "g"),
    ("latency_s", "Seconds", median, ".0f"),
    ("tokens", "Tokens", median, ",.0f"),
    ("output_tokens", "Output tokens", median, ",.0f"),
)


def _printable(text: str) -> str:
    return "".join(ch for ch in text if ch.isprintable())


def _used(attempt: dict[str, Any]) -> list[str] | None:
    calls = attempt.get("tool_calls")
    return None if calls is None else [_printable(bare_name(str(c.get("name", "")))) for c in calls]


def _names_document(ref: str, name: str) -> bool:
    wanted = {name.lower(), name.rsplit(".", 1)[0].lower()}
    return not wanted.isdisjoint(needle.lower() for needle in _document_needles(ref))


def measure(check: Check, attempt: dict[str, Any]) -> dict[str, Any]:
    used = _used(attempt)
    tools = check.expect.get("tools")
    cites = check.expect.get("cites")
    sources = attempt.get("sources")
    claims = (sources or {}).get("claims") or []
    refs = [str(c.get("ref")) for c in claims if c.get("kind") == "document" and c.get("verified")]
    usage = attempt.get("usage") or {}
    return {
        "right_tool": None if used is None or not tools else float(bool(set(used) & set(tools))),
        "cited": None
        if sources is None or not cites
        else mean(any(_names_document(ref, name) for ref in refs) for name in cites),
        "unverified": None if sources is None else sum(c.get("verified") is False for c in claims),
        "calls": None if used is None else len(used),
        "latency_s": attempt.get("latency_s"),
        "tokens": usage.get("total"),
        "output_tokens": usage.get("output"),
    }


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"attempts": len(rows)}
    for key, _, combine, _ in _COLUMNS:
        values = [r[key] for r in rows if r[key] is not None]
        out[key] = combine(values) if values else None
    return out


def summarise_behaviour(qs: QuestionSet, attempts: list[dict[str, Any]]) -> dict[str, Any]:
    by_id = {c.id: c for c in qs.checks}
    latest = {
        (a.get("check_id"), a.get("repeat")): a for a in attempts if a.get("check_id") in by_id and not a.get("error")
    }
    groups: dict[str, list[dict[str, Any]]] = {}
    tools: Counter[str] = Counter()
    for attempt in latest.values():
        check = by_id[attempt["check_id"]]
        row = measure(check, attempt)
        for group in {_printable(check.tags[0]) if check.tags else "untagged", ALL}:
            groups.setdefault(group, []).append(row)
        tools.update(set(_used(attempt) or []))
    order = sorted(groups, key=lambda g: (g == ALL, g))
    return {"groups": {g: _aggregate(groups[g]) for g in order}, "tools": dict(tools.most_common())}


def _table(behaviour: dict[str, Any]) -> list[str]:
    lines = [
        "| Group | Attempts | " + " | ".join(title for _, title, _, _ in _COLUMNS) + " |",
        "|---" * (len(_COLUMNS) + 2) + "|",
    ]
    for group, row in behaviour["groups"].items():
        cells = ["–" if row[key] is None else format(row[key], spec) for key, _, _, spec in _COLUMNS]
        lines.append(f"| {group} | {row['attempts']} | " + " | ".join(cells) + " |")
    return lines


def render_behaviour(now: dict[str, Any], previous: dict[str, Any] | None) -> list[str]:
    if not now["groups"]:
        return []
    lines = ["## Behaviour", "", *_table(now), ""]
    used = ", ".join(f"{name} {count}" for name, count in now["tools"].items())
    lines += [f"Attempts that used each tool: {used or 'none observed'}", ""]
    if previous and previous.get("groups"):
        lines += ["### Previous run", "", *_table(previous), ""]
    return lines
