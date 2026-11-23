from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence

from src.artifacts.search_sections import HEADING_SEPARATOR

MAX_TERMS = 6
MIN_TOKEN_CHARS = 3

_LINK_TARGET = re.compile(r"\]\([^()\s]*\)")
_URL = re.compile(r"(?:https?|ftp)://\S+|www\.\S+", re.IGNORECASE)
_TOKEN = re.compile(r"[^\W_]+|[^\w\s]")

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


def _words(text: str) -> list[str]:
    return [token for token in _TOKEN.findall(_normal(text)) if token[:1].isalnum()]


def _usable(token: str) -> bool:
    return token[:1].isalnum() and len(token) >= MIN_TOKEN_CHARS and not token.isdigit() and token not in STOPWORDS


def term_counts(texts: Iterable[str], excluded: frozenset[str] = frozenset()) -> Counter[str]:
    counts: Counter[str] = Counter()
    for text in texts:
        clean = _URL.sub(" ", _LINK_TARGET.sub("] ", _normal(text)))
        previous: str | None = None
        for token in _TOKEN.findall(clean):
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
) -> list[str]:
    source = term_counts(source_texts, excluded)
    target = term_counts(target_texts, excluded)
    shared = {term: min(source[term], target[term]) for term in source.keys() & target.keys()}
    for term in [t for t in shared if " " in t]:
        for word in term.split(" "):
            if shared.get(word) == shared[term]:
                shared[word] = 0
    ranked = sorted((term for term, count in shared.items() if count > 0), key=lambda t: (-shared[t], t))
    return ranked[: max(0, int(limit))]


def last_heading(path: str) -> str:
    return (path or "").split(HEADING_SEPARATOR)[-1].strip()


def coverage_pct(score: float) -> int:
    return max(0, min(100, round(float(score) * 100)))


def _quoted(heading: str) -> str:
    return f'"{heading}"' if heading else "the text without a heading"


def sentence(coverage: int, top_pair: dict[str, str] | None, terms: Sequence[str], section_level: bool) -> str:
    parts = [f"Matches this section at {coverage}%" if section_level else f"Covers {coverage}% of this document"]
    if top_pair is not None:
        parts.append(f"strongest match: {_quoted(top_pair['source_heading'])} and {_quoted(top_pair['heading'])}")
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
    section_level: bool = False,
) -> dict[str, object]:
    coverage = coverage_pct(score)
    top = (
        {"source_heading": last_heading(best_pair[0]), "heading": last_heading(best_pair[1])}
        if best_pair is not None
        else None
    )
    terms = shared_terms(source_texts, target_texts, excluded_words(labels))
    return {
        "coverage_pct": coverage,
        "top_pair": top,
        "shared_terms": terms,
        "sentence": sentence(coverage, top, terms, section_level),
    }
