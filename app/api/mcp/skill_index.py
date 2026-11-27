from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Callable
from typing import Any

from src.mcp_tooling import SEARCH_MAX_CHARS_ENV, SEARCH_TRUNCATED_MARK, search_max_chars, wire_size

INDEX_FIELDS = ("marketplace_id", "plugin_name", "skill_name", "name", "description", "invocation")
MATCH_FIELDS = ("skill_name", "plugin_name", "name", "description")
LABEL_FIELDS = ("skill_name", "plugin_name", "name")
PROSE_FIELDS = ("body", "description")

SortKey = tuple[int, str, str, str]


def _text(skill: dict, fields: tuple[str, ...]) -> str:
    return " ".join(str(skill.get(f) or "") for f in fields).lower()


def _identity(skill: dict) -> tuple[str, str, str]:
    return (
        str(skill.get("marketplace_id") or ""),
        str(skill.get("plugin_name") or ""),
        str(skill.get("skill_name") or ""),
    )


def _rank(skill: dict, phrase: str, words: list[str]) -> int:
    if phrase in (str(skill.get("skill_name") or "").lower(), str(skill.get("name") or "").lower()):
        return 0
    label = _text(skill, LABEL_FIELDS)
    return 1 if all(w in label for w in words) else 2


def match_skills(
    skills: list[dict], query: str, plugin_name: str | None, marketplace_id: str | None
) -> tuple[list[tuple[SortKey, dict]], str]:
    scoped = [
        s
        for s in skills
        if (plugin_name is None or s.get("plugin_name") == plugin_name)
        and (marketplace_id is None or s.get("marketplace_id") == marketplace_id)
    ]
    words = query.lower().split()
    if not words:
        return sorted(((0, *_identity(s)), s) for s in scoped), "all"
    haystacks = [(s, _text(s, MATCH_FIELDS)) for s in scoped]
    every = [s for s, text in haystacks if all(w in text for w in words)]
    if every:
        phrase = " ".join(words)
        return sorted(((_rank(s, phrase, words), *_identity(s)), s) for s in every), "every_word"
    counted = [(sum(w in text for w in words), s) for s, text in haystacks]
    some = sorted(((-n, *_identity(s)), s) for n, s in counted if n)
    return some, ("any_word" if some else "none")


def _fingerprint(query: str, plugin_name: str | None, marketplace_id: str | None, with_body: bool) -> str:
    key = json.dumps([" ".join(query.lower().split()), plugin_name, marketplace_id, with_body])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def _cursor(last: SortKey, fingerprint: str) -> str:
    raw = json.dumps({"after": list(last), "f": fingerprint}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _cursor_after(cursor: str, fingerprint: str) -> SortKey | None:
    try:
        decoded = json.loads(base64.urlsafe_b64decode(cursor.strip().encode("ascii")))
    except (ValueError, binascii.Error, UnicodeError):
        return None
    if not isinstance(decoded, dict) or decoded.get("f") != fingerprint:
        return None
    after = decoded.get("after")
    if (
        not isinstance(after, list)
        or len(after) != 4
        or not isinstance(after[0], int)
        or not all(isinstance(part, str) for part in after[1:])
    ):
        return None
    return (after[0], after[1], after[2], after[3])


def _entry(skill: dict, with_body: bool) -> dict:
    entry = {f: skill.get(f) for f in INDEX_FIELDS}
    if with_body:
        entry["body"] = skill.get("body") or ""
    return entry


def _shorten_entry(entry: dict, cap: int) -> dict:
    fields = [f for f in PROSE_FIELDS if isinstance(entry.get(f), str) and len(entry[f]) > cap]
    cut = {f: entry[f][:cap].rstrip() + SEARCH_TRUNCATED_MARK for f in fields}
    return {**entry, **cut, "truncated": True, "truncated_fields": fields}


def _next_step(*, total: int, remaining: int, filtered: bool, skill_read_on: bool, shortened: list[str]) -> str:
    steps: list[str] = []
    if total == 0:
        where, drop = (" in this plugin_name or marketplace_id", " or drop a filter") if filtered else ("", "")
        steps.append(
            f"No skill matched{where}: try other words{drop}, or call skills without arguments "
            "to page through every skill."
        )
    if remaining:
        steps.append(
            f"{remaining} more skill(s) match: call skills again with cursor=next_cursor and the same "
            "query, plugin_name and marketplace_id, or narrow with query."
        )
    if skill_read_on:
        steps.append(
            "Read a skill's instructions with skill_read(skill_name=..., plugin_name=..., marketplace_id=...) "
            "before following it."
        )
    else:
        steps.append("Each entry carries the skill's instructions in body.")
    if shortened:
        fields = " and ".join(shortened)
        steps.append(
            f"An entry marked truncated has its {fields} cut to fit the {SEARCH_MAX_CHARS_ENV} tool output budget"
            + (
                "; skill_read returns it whole."
                if skill_read_on
                else (
                    ", and this instance has no skill_read to read the rest: an admin can turn on "
                    f"mcp_skill_read or raise {SEARCH_MAX_CHARS_ENV}."
                )
            )
        )
    return " ".join(steps)


def _blank_to_none(value: str | None) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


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
    plugin_name, marketplace_id = _blank_to_none(plugin_name), _blank_to_none(marketplace_id)
    query = query or ""
    fingerprint = _fingerprint(query, plugin_name, marketplace_id, with_body)
    matched, match = match_skills(skills, query, plugin_name, marketplace_id)
    if (cursor or "").strip():
        after = _cursor_after(cursor, fingerprint)
        if after is None:
            return {
                "error": "invalid_cursor",
                "message": "This cursor is not from a skills page with the same query, plugin_name and "
                "marketplace_id. Call skills again without cursor.",
            }
        matched = [(key, s) for key, s in matched if key > after]
    total = len(matched)
    rest = [(key, _entry(s, with_body)) for key, s in matched]

    def page(kept: list[tuple[SortKey, dict]]) -> dict:
        entries = [entry for _, entry in kept]
        remaining = total - len(kept)
        shortened = sorted({f for e in entries for f in e.get("truncated_fields") or ()})
        result: dict[str, Any] = {
            "skills": entries,
            "total": total,
            "match": match,
            "has_more": remaining > 0,
            "next_cursor": _cursor(kept[-1][0], fingerprint) if remaining and kept else None,
            "next_step": _next_step(
                total=total,
                remaining=remaining,
                filtered=plugin_name is not None or marketplace_id is not None,
                skill_read_on=skill_read_on,
                shortened=shortened,
            ),
        }
        if match == "any_word":
            result["note"] = "No skill matched every word of query; these match some of them, best first."
        return result

    if effective <= 0 or wire_size(page(rest)) <= effective:
        return page(rest)
    kept = _largest_fitting(lambda k: page(rest[:k]), len(rest) - 1, effective) if rest else 0
    if kept:
        return page(rest[:kept])
    if rest:
        shortened = _first_entry_shortened(rest[0], page, effective)
        if shortened is not None:
            return shortened
    return {
        "error": "budget_too_small",
        "message": f"The {effective:,}-character tool output budget ({SEARCH_MAX_CHARS_ENV}) is too small to "
        "list one skill; raise it.",
    }


def _largest_fitting(build: Callable[[int], dict], most: int, budget: int) -> int:
    lo, hi = 0, most
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if wire_size(build(mid)) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _first_entry_shortened(
    first: tuple[SortKey, dict], page: Callable[[list[tuple[SortKey, dict]]], dict], budget: int
) -> dict | None:
    key, entry = first
    longest = max((len(entry[f]) for f in PROSE_FIELDS if isinstance(entry.get(f), str)), default=0)
    cap = _largest_fitting(lambda c: page([(key, _shorten_entry(entry, c))]), longest, budget)
    candidate = page([(key, _shorten_entry(entry, cap))])
    return candidate if wire_size(candidate) <= budget else None
