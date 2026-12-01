from __future__ import annotations

import re
import unicodedata

CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_INVISIBLE_NAME_CHAR_RE = re.compile(
    r"[\u115f\u1160\u2065\u2800\u3164\uffa0\ufff0-\ufff8\U0001d159\U000e0000-\U000e0fff]"
)
_ZERO_WIDTH_JOINER = "\u200d"


def has_visible_character(text: str) -> bool:
    return any(
        not ch.isspace()
        and unicodedata.category(ch) not in {"Cc", "Cf", "Cs", "Mn", "Me"}
        and not _INVISIBLE_NAME_CHAR_RE.fullmatch(ch)
        for ch in text
    )


def has_invisible_format(text: str) -> bool:
    return any(unicodedata.category(ch) in {"Cf", "Cs"} and ch != _ZERO_WIDTH_JOINER for ch in text)


def is_plain_text(text: str) -> bool:
    return not CONTROL_CHAR_RE.search(text) and not has_invisible_format(text)


def to_plain_text(text: str) -> str:
    spaced = CONTROL_CHAR_RE.sub(" ", text)
    return "".join(ch for ch in spaced if not has_invisible_format(ch))
