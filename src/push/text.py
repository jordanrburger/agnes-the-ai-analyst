from __future__ import annotations

import regex


def clip(text: str, limit: int) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    cut = collapsed[: limit - 1]
    if " " in cut and collapsed[limit - 1] != " ":
        cut = cut.rsplit(" ", 1)[0]
    else:
        cut = collapsed[: _grapheme_end(collapsed, limit - 1)]
    cut = cut.rstrip()
    return cut + "\u2026" if cut else ""


def _grapheme_end(text: str, end: int) -> int:
    kept = 0
    for cluster in regex.finditer(r"\X", text):
        if cluster.end() > end:
            break
        kept = cluster.end()
    return kept
