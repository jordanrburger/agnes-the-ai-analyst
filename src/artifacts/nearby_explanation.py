from __future__ import annotations

import html
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence

from src.artifacts.search_sections import HEADING_SEPARATOR

MAX_TERMS = 6
MIN_TOKEN_CHARS = 3
MAX_ATTRIBUTE_WORDS = 8

_LINK_TARGET = re.compile(r"\]\([^()\s]*\)")
_URL = re.compile(r"(?:https?|ftp)://\S+|www\.\S+", re.IGNORECASE)
_TOKEN = re.compile(r"[^\W_]+|[^\w\s]")
_TAG = re.compile(r"<[^<>]*>")

STOPWORDS = frozenset(
    """
    a about above after again against all also am an and any are aren as at be because been before being below
    between both but by can cannot could did do does doing done down during each either else etc even ever every
    few for from further get gets got had has have having he her here hers him his how however i if in into is
    isn it its itself just less let like made make many may me might more most much must my need needs neither no
    nor not now of off on once one only or other others our ours out over own per same she should since so some
    such than that the their theirs them then there these they this those through thus to too under until up upon
    us use used uses using very via was we were what when where whether which while who whom whose why will with
    within without would yet you your yours
    aby ale ani ano asi až bez bude budou by byl byla byli bylo být co což či další dle do ho i jak jako je jeho
    jej její jejich jen ještě již jsem jsme jsou jste k kde kdy když ke která které kterou který kteří mezi mi
    mít mně mu my na nad ne než nebo nejsou není něco ni nic o od ode on ona oni ono pak po pod podle pokud
    pouze pro proto protože před při s se si sice své svůj ta tak také tam tato te tedy ten tento teto tím to
    toho tohle tom tomto tomu tu tuto ty u už v ve více však všech všechny z za ze že
    """.split()
)


def _normal(text: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", text or "").casefold())


def _label_key(text: str) -> str:
    return " ".join(_normal(text).split())


def _without_attributes(text: str) -> str:
    kept: list[str] = []
    closing = ""
    skipped = 0
    for chunk in text.split():
        if closing and skipped < MAX_ATTRIBUTE_WORDS:
            skipped += 1
            if closing in chunk:
                closing = ""
            continue
        closing = ""
        if "=" in chunk:
            value = chunk[chunk.index("=") + 1 :]
            if value[:1] in ('"', "'") and value[0] not in value[1:]:
                closing = value[0]
                skipped = 0
            kept.append(".")
            continue
        kept.append(chunk)
    return " ".join(kept)


def _plain(text: str) -> str:
    decoded = _TAG.sub(" ", _normal(html.unescape(_TAG.sub(" ", text or ""))))
    return _without_attributes(_URL.sub(" . ", _LINK_TARGET.sub("] ", decoded)))


def plain_text(text: str) -> str:
    return _plain(text)


def _words(text: str) -> list[str]:
    return [token for token in _TOKEN.findall(_normal(text)) if token[:1].isalnum()]


def _usable(token: str) -> bool:
    return token[:1].isalnum() and len(token) >= MIN_TOKEN_CHARS and not token.isdigit() and token not in STOPWORDS


def term_counts(texts: Iterable[str], excluded: frozenset[str] = frozenset(), *, plain: bool = False) -> Counter[str]:
    counts: Counter[str] = Counter()
    for text in texts:
        previous: str | None = None
        for token in _TOKEN.findall(text if plain else _plain(text)):
            if not _usable(token) or token in excluded:
                previous = None
                continue
            counts[token] += 1
            if previous is not None:
                counts[f"{previous} {token}"] += 1
            previous = token
    return counts


def excluded_words(labels: Iterable[str]) -> frozenset[str]:
    return frozenset(word for label in labels for word in _words(label or ""))


def shared_terms(
    source_texts: Sequence[str],
    target_texts: Sequence[str],
    excluded: frozenset[str] = frozenset(),
    limit: int = MAX_TERMS,
    common: frozenset[str] = frozenset(),
) -> list[str]:
    source = term_counts(source_texts, excluded)
    target = term_counts(target_texts, excluded)
    shared = {term: min(source[term], target[term]) for term in source.keys() & target.keys() if term not in common}
    for term in [t for t in shared if " " in t]:
        for word in term.split(" "):
            if shared.get(word) == shared[term]:
                shared[word] = 0
    ranked = sorted((term for term, count in shared.items() if count > 0), key=lambda t: (-shared[t], t))
    return ranked[: max(0, int(limit))]


def top_heading(path: str, titles: Iterable[str] = ()) -> str:
    keys = {_label_key(title) for title in titles if title}
    kept = [part.strip() for part in (path or "").split(HEADING_SEPARATOR) if part.strip()]
    kept = [part for part in kept if _label_key(part) not in keys]
    return kept[-1] if kept else ""


def coverage_pct(score: float) -> int:
    return max(0, min(100, round(float(score) * 100)))


def sentence(coverage: int, top_pair: dict[str, str] | None, terms: Sequence[str], section_level: bool) -> str:
    parts = [f"Matches this section at {coverage}%" if section_level else f"Covers {coverage}% of this document"]
    if top_pair is not None and top_pair["source_heading"] and top_pair["heading"]:
        source_heading, heading = top_pair["source_heading"], top_pair["heading"]
        if source_heading.strip().casefold() == heading.strip().casefold():
            parts.append(f'strongest match: "{heading}"')
        else:
            parts.append(f'strongest match: "{source_heading}" and "{heading}"')
    if terms:
        parts.append("shared terms: " + ", ".join(terms))
    return "; ".join(parts) + "."


def explanation(
    score: float,
    best_pair: tuple[str, str] | None,
    source_texts: Sequence[str],
    target_texts: Sequence[str],
    labels: Iterable[str],
    *,
    source_titles: Sequence[str] = (),
    target_titles: Sequence[str] = (),
    common: frozenset[str] = frozenset(),
    section_level: bool = False,
) -> dict[str, object]:
    coverage = coverage_pct(score)
    top: dict[str, str] | None = None
    if best_pair is not None:
        source_heading = top_heading(best_pair[0], source_titles)
        heading = top_heading(best_pair[1], target_titles)
        top = (
            {"source_heading": source_heading, "heading": heading}
            if source_heading and heading
            else {"source_heading": "", "heading": ""}
        )
    terms = shared_terms(source_texts, target_texts, excluded_words(labels), common=common)
    return {
        "coverage_pct": coverage,
        "top_pair": top,
        "shared_terms": terms,
        "sentence": sentence(coverage, top, terms, section_level),
    }
