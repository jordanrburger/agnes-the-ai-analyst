from __future__ import annotations

import re
import unicodedata

CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_ZERO_WIDTH_JOINER = "\u200d"


def has_invisible_format(text: str) -> bool:
    return any(unicodedata.category(ch) in {"Cf", "Cs"} and ch != _ZERO_WIDTH_JOINER for ch in text)


def is_plain_text(text: str) -> bool:
    return not CONTROL_CHAR_RE.search(text) and not has_invisible_format(text)


def to_plain_text(text: str) -> str:
    spaced = CONTROL_CHAR_RE.sub(" ", text)
    return "".join(ch for ch in spaced if not has_invisible_format(ch))
