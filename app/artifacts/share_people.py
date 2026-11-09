from __future__ import annotations

import re
import unicodedata

MIN_WORD = 3
STEM = 3
MAX_SUFFIX = 3

_WORD = re.compile(r"[a-z0-9]+")


def folded(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return " ".join("".join(c for c in decomposed if not unicodedata.combining(c)).casefold().split())


def words(text: str) -> list[str]:
    return _WORD.findall(folded(text))


def _same_word(said: str, name: str) -> bool:
    if said == name:
        return True
    stem = max(STEM, len(name) - 2)
    return stem <= len(said) <= len(name) + MAX_SUFFIX and len(name) >= STEM and said[:stem] == name[:stem]


def fits_name(ref: str, email: str, name: str) -> bool:
    if folded(ref) in {folded(email), folded(name)}:
        return True
    said = [w for w in words(ref) if len(w) >= MIN_WORD]
    names = [w for label in (email.split("@", 1)[0], name) for w in words(label) if len(w) >= MIN_WORD]
    return bool(said) and all(any(_same_word(s, n) for n in names) for s in said)


def search_terms(ref: str) -> list[str]:
    terms = [ref.strip()[:64], *sorted((w for w in words(ref) if len(w) >= MIN_WORD), key=len, reverse=True)]
    unique = {folded(t): t for t in reversed(terms) if len(t) >= 2}
    return list(reversed(unique.values()))


__all__ = ["fits_name", "folded", "search_terms", "words"]
