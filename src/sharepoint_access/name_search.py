from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

_TYPE_PREFIX = re.compile(r"[a-z][a-z0-9_]*")
_ALIAS_SLUG = "split_part(fa.natural_key, ':', 2)"
_LATIN_WITHOUT_DECOMPOSITION = str.maketrans(
    {"ø": "o", "ł": "l", "đ": "d", "ð": "d", "ı": "i", "æ": "ae", "œ": "oe", "ß": "ss", "þ": "th"}
)


@dataclass(frozen=True)
class NameMatch:
    match_sql: str
    exact_sql: str
    prefix_sql: str
    params: dict[str, Any]


def regex_literal(text: str) -> str:
    return "".join(("\\" + ch) if (ch.isascii() and not ch.isalnum()) else ch for ch in text)


def slug(text: str) -> str:
    folded = "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))
    spaced = folded.casefold().translate(_LATIN_WITHOUT_DECOMPOSITION).replace("&", " and ")
    return "-".join("".join(ch if ch.isalnum() else " " for ch in spaced).split())


def query_forms(q_clean: str, min_length: int) -> list[str]:
    literal = q_clean.casefold().replace(" ", "-")
    type_part, sep, name_part = q_clean.partition(":")
    prefix = type_part.strip().casefold()
    if sep and _TYPE_PREFIX.fullmatch(prefix):
        name_slug = slug(name_part)
        slugged = f"{prefix}:{name_slug}" if name_slug else ""
    else:
        slugged = slug(q_clean)
    return [literal] if len(slugged) < min_length or slugged == literal else [literal, slugged]


def _like_escaped(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def name_match(q_clean: str, *, min_length: int, short_length: int) -> NameMatch:
    params: dict[str, Any] = {}
    match: list[str] = []
    exact: list[str] = []
    prefix: list[str] = []
    for i, form in enumerate(query_forms(q_clean, min_length)):
        escaped = _like_escaped(form)
        params[f"q_norm{i}"] = form
        params[f"q_prefix{i}"] = f"{escaped}%"
        exact.append(f"{_ALIAS_SLUG} = :q_norm{i}")
        prefix.append(f"{_ALIAS_SLUG} ILIKE :q_prefix{i} ESCAPE '\\'")
        if len(form) < short_length:
            params[f"q_token_re{i}"] = "(^|[^[:alnum:]])" + regex_literal(form)
            match.append(f"{_ALIAS_SLUG} ~* :q_token_re{i}")
        else:
            params[f"q_substr{i}"] = f"%{escaped}%"
            match.append(f"fa.natural_key ILIKE :q_substr{i} ESCAPE '\\'")
    return NameMatch("(" + " OR ".join(match) + ")", " OR ".join(exact), " OR ".join(prefix), params)
