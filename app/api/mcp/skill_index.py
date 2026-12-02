from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Callable
from typing import Any

from src.mcp_tooling import (
    SEARCH_MAX_CHARS_ENV,
    _apply_cap,
    _largest_fitting_cap,
    search_max_chars,
    wire_size,
)

_INDEX_FIELDS = ("marketplace_id", "plugin_name", "skill_name", "name", "description", "invocation")
_MATCH_FIELDS = ("skill_name", "plugin_name", "name", "description")
_LABEL_FIELDS = ("skill_name", "plugin_name", "name")
_PROSE_FIELDS = ("body", "description")

SortKey = tuple[int, str, str, str]


def _field(skill: dict, field: str) -> str:
    return str(skill.get(field) or "")


def _text(skill: dict, fields: tuple[str, ...]) -> str:
    return " ".join(_field(skill, f) for f in fields).lower()


def _identity(skill: dict) -> tuple[str, str, str]:
    return _field(skill, "marketplace_id"), _field(skill, "plugin_name"), _field(skill, "skill_name")


def _rank(skill: dict, phrase: str, words: list[str]) -> int:
    if phrase in (_field(skill, "skill_name").lower(), _field(skill, "name").lower()):
        return 0
    label = _text(skill, _LABEL_FIELDS)
    return 1 if all(w in label for w in words) else 2


def _match_skills(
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
    haystacks = [(s, _text(s, _MATCH_FIELDS)) for s in scoped]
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


def _cursor(last: SortKey, fingerprint: str, match: str) -> str:
    raw = json.dumps({"after": list(last), "f": fingerprint, "m": match}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _cursor_after(cursor: str, fingerprint: str) -> tuple[SortKey, str] | None:
    try:
        decoded = json.loads(base64.urlsafe_b64decode(cursor.strip().encode("ascii")))
    except (ValueError, binascii.Error, UnicodeError):
        return None
    if not isinstance(decoded, dict) or decoded.get("f") != fingerprint or not isinstance(decoded.get("m"), str):
        return None
    after = decoded.get("after")
    if (
        not isinstance(after, list)
        or len(after) != 4
        or not isinstance(after[0], int)
        or not all(isinstance(part, str) for part in after[1:])
    ):
        return None
    return (after[0], after[1], after[2], after[3]), decoded["m"]


def _entry(skill: dict, with_body: bool) -> dict:
    entry = {f: skill.get(f) for f in _INDEX_FIELDS}
    if with_body:
        entry["body"] = skill.get("body") or ""
    return entry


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
        tail = (
            "; skill_read returns it whole."
            if skill_read_on
            else ", and this instance has no skill_read to read the rest: an admin can turn on "
            f"mcp_skill_read or raise {SEARCH_MAX_CHARS_ENV}."
        )
        steps.append(
            f"An entry marked truncated has its {fields} cut to fit the {SEARCH_MAX_CHARS_ENV} tool output budget{tail}"
        )
    return " ".join(steps)


def _blank_to_none(value: str | None) -> str | None:
    return (value or "").strip() or None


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
    fingerprint = _fingerprint(query, plugin_name, marketplace_id, with_body)
    matched, match = _match_skills(skills, query, plugin_name, marketplace_id)
    total = len(matched)
    if cursor.strip():
        parsed = _cursor_after(cursor, fingerprint)
        if parsed is None:
            return {
                "error": "invalid_cursor",
                "message": "This cursor is not from a skills page with the same query, plugin_name and "
                "marketplace_id. Call skills again without cursor.",
            }
        after, cursor_match = parsed
        if cursor_match != match:
            return {
                "error": "results_changed",
                "message": "The skills matching this query changed since the previous page. Call skills again "
                "without cursor.",
            }
        matched = [(key, s) for key, s in matched if key > after]
    rest = [(key, _entry(s, with_body)) for key, s in matched]

    def page(kept: list[tuple[SortKey, dict]]) -> dict:
        entries = [entry for _, entry in kept]
        remaining = len(rest) - len(kept)
        shortened = sorted({f for e in entries for f in e.get("truncated_fields") or ()})
        result: dict[str, Any] = {
            "skills": entries,
            "total": total,
            "match": match,
            "has_more": remaining > 0,
            "next_cursor": _cursor(kept[-1][0], fingerprint, match) if remaining else None,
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

    full = page(rest)
    if effective <= 0 or wire_size(full) <= effective:
        return full
    if rest:
        kept = _largest_fitting_cap(lambda k: page(rest[:k]), len(rest) - 1, effective)
        if kept:
            return page(rest[:kept])
        shortened = _first_entry_shortened(rest[0], page, effective)
        if shortened is not None:
            return shortened
    return {
        "error": "budget_too_small",
        "message": f"The {effective:,}-character tool output budget ({SEARCH_MAX_CHARS_ENV}) is too small to "
        "list one skill; raise it.",
    }


def _first_entry_shortened(
    first: tuple[SortKey, dict], page: Callable[[list[tuple[SortKey, dict]]], dict], budget: int
) -> dict | None:
    key, entry = first
    longest = max((len(entry[f]) for f in _PROSE_FIELDS if isinstance(entry.get(f), str)), default=0)
    cap = _largest_fitting_cap(
        lambda c: page([(key, _apply_cap([entry], c, text_fields=_PROSE_FIELDS)[0])]), longest, budget
    )
    candidate = page([(key, _apply_cap([entry], cap, text_fields=_PROSE_FIELDS)[0])])
    return candidate if wire_size(candidate) <= budget else None
