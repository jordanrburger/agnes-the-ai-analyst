from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from typing import Any

MAX_TERMS = 12


def _accent_table() -> tuple[str, str]:
    accented, plain = [], []
    for code in (*range(0xC0, 0x250), *range(0x1E00, 0x1F00)):
        letter = chr(code)
        base = unicodedata.normalize("NFD", letter)[0]
        if letter == letter.lower() and base != letter and base.isascii() and base.isalpha():
            accented.append(letter)
            plain.append(base)
    return "".join(accented), "".join(plain)


ACCENTED, PLAIN = _accent_table()
FOLD_PARAMS: dict[str, str] = {"fold_from": ACCENTED, "fold_to": PLAIN}


def search_terms(q: str | None) -> list[str]:
    return (q or "").split()[:MAX_TERMS]


def escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def folded(expr: str) -> str:
    return f"translate(lower({expr}), :fold_from, :fold_to)"


def haystack(fields: Sequence[str]) -> str:
    return folded(f"concat_ws(' ', {', '.join(fields)})")


def term_matches(
    fields: Sequence[str], q: str | None, *, prefix: str = "term"
) -> list[tuple[str, str, dict[str, Any]]]:
    text = haystack(fields)
    return [
        (
            term,
            f"{text} LIKE {folded(f':{prefix}{i}')} ESCAPE '\\'",
            {f"{prefix}{i}": f"%{escape_like(term)}%", **FOLD_PARAMS},
        )
        for i, term in enumerate(search_terms(q))
    ]


def all_terms(fields: Sequence[str], q: str | None, *, prefix: str = "term") -> tuple[list[str], dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    for _term, clause, bound in term_matches(fields, q, prefix=prefix):
        clauses.append(clause)
        params |= bound
    return clauses, params


def all_terms_positional(fields: Sequence[str], q: str | None) -> tuple[list[str], list[Any]]:
    text = f"translate(lower(concat_ws(' ', {', '.join(fields)})), ?, ?)"
    clauses: list[str] = []
    params: list[Any] = []
    for term in search_terms(q):
        clauses.append(f"{text} LIKE translate(lower(?), ?, ?) ESCAPE '\\'")
        params.extend([ACCENTED, PLAIN, f"%{escape_like(term)}%", ACCENTED, PLAIN])
    return clauses, params
