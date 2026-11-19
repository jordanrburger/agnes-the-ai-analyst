"""The four random words of an artifact's readable link (``/a/<words>``).

The words come from ``wordlist/words.txt`` (EFF short wordlist 1, CC BY 4.0,
words removed; see ``wordlist/LICENSE.md``). They are the artifact's key, so
each one is drawn with :mod:`secrets`. Input is matched exactly: ASCII
lower-casing is the only change made to it, nothing is repaired or guessed.
"""

from __future__ import annotations

import re
import secrets
import string
from pathlib import Path

WORD_COUNT = 4
SEPARATOR = "-"

_WORDLIST = Path(__file__).resolve().parent / "wordlist" / "words.txt"
WORD_LIST: tuple[str, ...] = tuple(
    line.strip() for line in _WORDLIST.read_text(encoding="ascii").splitlines() if line.strip()
)
WORDS: frozenset[str] = frozenset(WORD_LIST)

_SHAPE = re.compile(r"[a-z]+(?:-[a-z]+){3}")
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def new_words() -> str:
    """Four words drawn independently and uniformly, joined by ``-``."""
    return SEPARATOR.join(secrets.choice(WORD_LIST) for _ in range(WORD_COUNT))


def normalize(raw: str | None) -> str | None:
    """The canonical form of ``raw``, or ``None`` when it is not four listed words."""
    if not raw or len(raw) > 64:
        return None
    candidate = raw.translate(_ASCII_LOWER)
    if not _SHAPE.fullmatch(candidate):
        return None
    if not all(word in WORDS for word in candidate.split(SEPARATOR)):
        return None
    return candidate


__all__ = ["SEPARATOR", "WORDS", "WORD_COUNT", "WORD_LIST", "new_words", "normalize"]
