from __future__ import annotations

import unicodedata

PATH_JOIN = " / "


def fold(value: str | None) -> str:
    if not value:
        return ""
    if value.isascii():
        return value.casefold()
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def terms(q: str) -> list[str]:
    return [t for t in fold(q).split() if t]


def matches_all(haystack: str, wanted: list[str]) -> bool:
    folded = fold(haystack)
    return all(term in folded for term in wanted)


def split_path(value: str) -> list[str]:
    return [part.strip() for part in (value or "").split("/") if part.strip()]
