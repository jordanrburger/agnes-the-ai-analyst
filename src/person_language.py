from __future__ import annotations

import logging
import re

from src.repositories import user_preferences_repo

logger = logging.getLogger(__name__)

DEFAULT_LANGUAGE = "en"
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_CZECH_LETTERS = frozenset("ěščřžůťďň")
_CZECH_WORDS = frozenset(
    {
        "a",
        "ano",
        "ale",
        "jak",
        "je",
        "jsem",
        "jsi",
        "kdy",
        "kolik",
        "mi",
        "mám",
        "na",
        "ne",
        "pošli",
        "prosím",
        "se",
        "to",
        "už",
        "v",
        "co",
        "že",
        "ať",
        "zeptej",
        "mu",
        "jeho",
        "tak",
        "taky",
        "nebo",
        "proč",
    }
)
_ENGLISH_WORDS = frozenset(
    {
        "the",
        "and",
        "is",
        "are",
        "what",
        "how",
        "please",
        "can",
        "you",
        "my",
        "to",
        "of",
        "for",
        "with",
        "send",
        "ask",
        "when",
        "why",
        "yes",
        "no",
    }
)


def detect(texts: list[str]) -> str | None:
    votes = [found for found in (_detect_one(text) for text in texts) if found]
    if not votes:
        return None
    czech, english = votes.count("cs"), votes.count("en")
    if czech == english:
        return votes[0]
    return "cs" if czech > english else "en"


def _detect_one(text: str) -> str | None:
    words = _WORD.findall(str(text or "").lower())
    if not words:
        return None
    czech = sum(1 for w in words if w in _CZECH_WORDS) * 2 + sum(1 for w in words for ch in w if ch in _CZECH_LETTERS)
    english = sum(1 for w in words if w in _ENGLISH_WORDS) * 2
    if czech >= 2 and czech > english:
        return "cs"
    if english >= 2 and english > czech:
        return "en"
    return None


def person_language(user_id: str | None) -> str:
    if not user_id:
        return DEFAULT_LANGUAGE
    try:
        preferred = user_preferences_repo().get_language(str(user_id))
        if preferred:
            return str(preferred)
    except Exception:
        logger.warning("language preference of %s unreadable", user_id, exc_info=True)
    try:
        found = detect(user_preferences_repo().recent_user_texts(str(user_id)))
    except Exception:
        logger.warning("recent messages of %s unreadable", user_id, exc_info=True)
        found = None
    return found or DEFAULT_LANGUAGE

