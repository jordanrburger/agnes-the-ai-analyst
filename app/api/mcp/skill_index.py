from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

from src.mcp_tooling import SEARCH_MAX_CHARS_ENV, SEARCH_TRUNCATED_MARK, search_max_chars, wire_size

INDEX_FIELDS = ("marketplace_id", "plugin_name", "skill_name", "name", "description", "invocation")
MATCH_FIELDS = ("skill_name", "plugin_name", "name", "description")
LABEL_FIELDS = ("skill_name", "plugin_name", "name")
PROSE_FIELDS = ("body", "description")


def _text(skill: dict, fields: tuple[str, ...]) -> str:
    return " ".join(str(skill.get(f) or "") for f in fields).lower()


def _rank(skill: dict, phrase: str, words: list[str]) -> int:
    if phrase in (str(skill.get("skill_name") or "").lower(), str(skill.get("name") or "").lower()):
        return 0
    label = _text(skill, LABEL_FIELDS)
    return 1 if all(w in label for w in words) else 2


def match_skills(
    skills: list[dict], query: str, plugin_name: str | None, marketplace_id: str | None
) -> tuple[list[dict], str]:
    scoped = [
        s
        for s in skills
        if (plugin_name is None or s.get("plugin_name") == plugin_name)
        and (marketplace_id is None or s.get("marketplace_id") == marketplace_id)
    ]
    words = query.lower().split()
    if not words:
        return scoped, "all"
    haystacks = [(s, _text(s, MATCH_FIELDS)) for s in scoped]
    every = [s for s, text in haystacks if all(w in text for w in words)]
    if every:
        phrase = " ".join(words)
        return sorted(every, key=lambda s: _rank(s, phrase, words)), "every_word"
    counted = [(sum(w in text for w in words), s) for s, text in haystacks]
    some = [s for n, s in sorted(counted, key=lambda pair: -pair[0]) if n]
    return some, ("any_word" if some else "none")


def _fingerprint(query: str, plugin_name: str | None, marketplace_id: str | None, with_body: bool) -> str:
    key = json.dumps([" ".join(query.lower().split()), plugin_name, marketplace_id, with_body])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def _cursor(offset: int, fingerprint: str) -> str:
    return f"{offset}.{fingerprint}"


def _cursor_offset(cursor: str, fingerprint: str) -> int | None:
    offset, _, mark = cursor.strip().partition(".")
    if mark != fingerprint or not offset.isdigit():
        return None
    return int(offset)


def _entry(skill: dict, with_body: bool) -> dict:
    entry = {f: skill.get(f) for f in INDEX_FIELDS}
    if with_body:
        entry["body"] = skill.get("body") or ""
    return entry


def _shorten_entry(entry: dict, cap: int) -> dict:
    fields = [f for f in PROSE_FIELDS if isinstance(entry.get(f), str) and len(entry[f]) > cap]
    cut = {f: entry[f][:cap].rstrip() + SEARCH_TRUNCATED_MARK for f in fields}
    return {**entry, **cut, "truncated": True, "truncated_fields": fields}


def _next_step(*, total: int, shown: int, start: int, has_more: bool, skill_read_on: bool, shortened: bool) -> str:
    steps: list[str] = []
    if total == 0:
        steps.append("No skill matched: try other words, or call skills without query to page through every skill.")
    if has_more:
        steps.append(
            f"{total - start - shown} more skill(s) match: call skills again with cursor=next_cursor and the same "
            "query, plugin_name and marketplace_id, or narrow with query."
        )
    if skill_read_on:
        steps.append(
            "Read a skill's instructions with skill_read(skill_name=..., plugin_name=..., marketplace_id=...) "
            "before following it."
        )
    elif shortened:
        steps.append(
            "A body marked truncated is cut to fit the tool output budget, and this instance has no skill_read "
            "to read the rest."
        )
    else:
        steps.append("Each entry carries the skill's instructions in body.")
    return " ".join(steps)


def skills_index(
    skills: list[dict],
    *,
    query: str = "",
    plugin_name: str | None = None,
    marketplace_id: str | None = None,
    cursor: str = "",
    skill_read_on: bool,
    budget: int | None = None,
) -> dict:
    effective = search_max_chars() if budget is None else budget
    with_body = not skill_read_on
    fingerprint = _fingerprint(query, plugin_name, marketplace_id, with_body)
    start = 0
    if cursor.strip():
        parsed = _cursor_offset(cursor, fingerprint)
        if parsed is None:
            return {
                "error": "invalid_cursor",
                "message": "This cursor is not from a skills page with the same query, plugin_name and "
                "marketplace_id. Call skills again without cursor.",
            }
        start = parsed
    matched, match = match_skills(skills, query, plugin_name, marketplace_id)
    entries = [_entry(s, with_body) for s in matched]
    total = len(entries)
    start = min(start, total)

    def page(kept: list[dict]) -> dict:
        end = start + len(kept)
        has_more = end < total
        result: dict[str, Any] = {
            "skills": kept,
            "total": total,
            "match": match,
            "has_more": has_more,
            "next_cursor": _cursor(end, fingerprint) if has_more else None,
            "next_step": _next_step(
                total=total,
                shown=len(kept),
                start=start,
                has_more=has_more,
                skill_read_on=skill_read_on,
                shortened=any(e.get("truncated") for e in kept),
            ),
        }
        if match == "any_word":
            result["note"] = "No skill matched every word of query; these match some of them, best first."
        return result

    rest = entries[start:]
    if effective <= 0 or wire_size(page(rest)) <= effective:
        return page(rest)
    kept = _largest_fitting(lambda k: page(rest[:k]), len(rest) - 1, effective)
    if kept:
        return page(rest[:kept])
    return _first_entry_shortened(rest[0], page, effective)


def _largest_fitting(build: Callable[[int], dict], most: int, budget: int) -> int:
    lo, hi = 0, most
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if wire_size(build(mid)) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _first_entry_shortened(entry: dict, page: Callable[[list[dict]], dict], budget: int) -> dict:
    longest = max((len(entry[f]) for f in PROSE_FIELDS if isinstance(entry.get(f), str)), default=0)
    cap = _largest_fitting(lambda c: page([_shorten_entry(entry, c)]), longest, budget)
    candidate = page([_shorten_entry(entry, cap)])
    if wire_size(candidate) <= budget:
        return candidate
    return {
        "error": "budget_too_small",
        "message": f"The {budget:,}-character tool output budget ({SEARCH_MAX_CHARS_ENV}) is too small to list "
        "one skill; raise it.",
    }
