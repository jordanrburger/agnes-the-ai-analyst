from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from src.corporate_memory.scope import MemoryReader

SWITCH = "memory_curator_routing"
GAP_MERGE_SWITCH = "memory_gap_merge_complete_linkage"
MATCH_SCORE = 0.6
MATCH_SHARED_WORDS = 2
DOMAIN_SCORE = 0.5
DOMAIN_MARGIN = 1.25
CONFIDENT_DOMAIN_SCORE = 0.75
CONFIDENT_DOMAIN_MARGIN = 1.5
_WORD = re.compile(r"[a-z0-9]{3,}")
_NEGATION = re.compile(r"\b(?:not|no|never|without|none)\b|n't\b")
_ASKS = re.compile(
    r"^(?:whether|what|which|who|whom|whose|when|where|why|how|is|are|was|were|do|does|did|can|could|should|"
    r"would|will|has|have)\b"
)
_ABSENCE = re.compile(r"^(?:there\s+(?:is|are|was|were)\s+)?(?:no|none|nothing|missing|lack(?:s|ing)?\s+of)\b")
_NOT_RECORDED = re.compile(
    r"\b(?:is|are|was|were)\s+not\s+(?:documented|defined|recorded|registered|written|known)\b"
    r"|\bdo(?:es)?\s*(?:not|n't)\s+exist\b"
    r"|\b(?:is|are|was|were)\s+(?:missing|absent|undefined|undocumented)\b"
)
_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "are",
        "with",
        "that",
        "this",
        "from",
        "any",
        "all",
        "not",
        "has",
        "have",
        "its",
        "was",
        "were",
        "into",
        "than",
        "then",
        "when",
        "which",
        "who",
        "per",
        "our",
        "their",
        "does",
        "did",
        "should",
        "would",
        "could",
        "can",
        "will",
        "what",
        "how",
        "why",
        "where",
        "there",
        "these",
        "those",
        "they",
        "them",
        "been",
        "being",
        "about",
        "whether",
        "official",
        "officially",
        "exist",
        "exists",
        "defined",
        "documented",
    }
)


def routing_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def strict_gap_merges_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(GAP_MERGE_SWITCH))


def is_question(subject: str) -> bool:
    text = " ".join(str(subject or "").lower().split())
    if not text:
        return False
    if text.endswith("?") or _ASKS.match(text):
        return True
    return not (_ABSENCE.match(text) or _NOT_RECORDED.search(text))


def _stem(word: str) -> str:
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3:
        return word[:-1]
    return word


@dataclass(frozen=True)
class Wording:
    negated: bool
    words: frozenset[str]


def wording(text: str) -> Wording:
    lowered = str(text or "").lower()
    return Wording(
        negated=bool(_NEGATION.search(lowered)),
        words=frozenset(_stem(w) for w in _WORD.findall(lowered) if w not in _STOP),
    )


def _overlap(left: frozenset[str], right: frozenset[str]) -> float:
    shared = len(left & right)
    if shared < MATCH_SHARED_WORDS:
        return 0.0
    return shared / min(len(left), len(right))


def match_score(left: Sequence[Wording], right: Sequence[Wording]) -> float:
    return max(
        (_overlap(a.words, b.words) for a in left for b in right if a.negated == b.negated),
        default=0.0,
    )


def _complete_clusters(items: Mapping[str, Sequence[Wording]], ids: list[str]) -> list[list[str]]:
    linked: set[tuple[str, str]] = set()
    pairs: list[tuple[float, str, str]] = []
    for i, left in enumerate(ids):
        for right in ids[i + 1 :]:
            score = match_score(items[left], items[right])
            if score >= MATCH_SCORE:
                linked.add((left, right))
                pairs.append((-score, left, right))
    member: dict[str, tuple[str, ...]] = {item_id: (item_id,) for item_id in ids}
    for _, left, right in sorted(pairs):
        a, b = member[left], member[right]
        if a == b or not all((min(x, y), max(x, y)) in linked for x in a for y in b):
            continue
        joined = tuple(sorted(a + b))
        for item_id in joined:
            member[item_id] = joined
    return [list(group) for group in sorted({group for group in member.values() if len(group) > 1})]


def clusters(items: Mapping[str, Sequence[Wording]], *, complete: bool = False) -> list[list[str]]:
    ids = sorted(items)
    if complete:
        return _complete_clusters(items, ids)
    parent = {item_id: item_id for item_id in ids}

    def find(item_id: str) -> str:
        while parent[item_id] != item_id:
            parent[item_id] = parent[parent[item_id]]
            item_id = parent[item_id]
        return item_id

    for i, left in enumerate(ids):
        for right in ids[i + 1 :]:
            if match_score(items[left], items[right]) >= MATCH_SCORE:
                a, b = find(left), find(right)
                if a != b:
                    parent[max(a, b)] = min(a, b)
    groups: dict[str, list[str]] = {}
    for item_id in ids:
        groups.setdefault(find(item_id), []).append(item_id)
    return [members for members in groups.values() if len(members) > 1]


def cluster_peers(items: Mapping[str, Sequence[Wording]], *, complete: bool = False) -> dict[str, list[str]]:
    peers: dict[str, list[str]] = {}
    for members in clusters(items, complete=complete):
        for member in members:
            peers[member] = [other for other in members if other != member]
    return peers


@dataclass(frozen=True)
class DomainProfile:
    domain_id: str
    wordings: tuple[Wording, ...]


def domain_profiles() -> list[DomainProfile]:
    from src.repositories import memory_domains_repo, memory_items_repo

    texts: dict[str, list[str]] = {}
    for row in memory_domains_repo().list(limit=1000):
        texts[str(row["id"])] = [f"{row.get('name') or ''} {row.get('description') or ''}"]
    for item in memory_items_repo().list_active_for_delivery(reader=MemoryReader.organisation()):
        for domain_id in item.get("domain_ids") or []:
            if str(domain_id) in texts:
                texts[str(domain_id)].append(f"{item.get('title') or ''} {item.get('statement') or ''}")
    return [
        DomainProfile(domain_id=domain_id, wordings=tuple(wording(text) for text in found))
        for domain_id, found in texts.items()
    ]


def _coverage(asked: Wording, known: Wording) -> float:
    shared = len(asked.words & known.words)
    if shared < MATCH_SHARED_WORDS or not asked.words:
        return 0.0
    return shared / len(asked.words)


def _single_best(scores: Mapping[str, float], floor: float, margin: float = DOMAIN_MARGIN) -> str | None:
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    if not ranked or ranked[0][1] < floor:
        return None
    if len(ranked) > 1 and ranked[0][1] < ranked[1][1] * margin:
        return None
    return ranked[0][0]


def domain_from_wording(
    texts: Iterable[str], profiles: Sequence[DomainProfile], *, confident: bool = False
) -> str | None:
    asked = [w for w in (wording(text) for text in texts) if w.words]
    scores = {
        profile.domain_id: max((_coverage(a, k) for a in asked for k in profile.wordings), default=0.0)
        for profile in profiles
    }
    if confident:
        coverage, margin = confidence_bar()
        return _single_best(scores, coverage, margin)
    return _single_best(scores, DOMAIN_SCORE)


def _bounded(key: str, default: float, lo: float, hi: float) -> float:
    from app.instance_config import get_value

    try:
        value = float(get_value("corporate_memory_v2", key, default=default))
    except (TypeError, ValueError, OverflowError):
        return default
    return min(max(value, lo), hi) if value == value else default


def confidence_bar() -> tuple[float, float]:
    return (
        _bounded("question_domain_coverage", CONFIDENT_DOMAIN_SCORE, 0.5, 1.0),
        _bounded("question_domain_margin", CONFIDENT_DOMAIN_MARGIN, 1.0, 10.0),
    )


def domain_from_neighbours(domain_lists: Iterable[Sequence[str]]) -> str | None:
    counts: Counter[str] = Counter(str(d) for domains in domain_lists for d in domains)
    return _single_best({k: float(v) for k, v in counts.items()}, 1.0)


@dataclass(frozen=True)
class GapRef:
    gap_id: str
    title: str
    domain_ids: tuple[str, ...]
    threads: frozenset[str]
    wordings: tuple[Wording, ...]
    person_set: bool = False


def gap_wordings(title: str, statement: str) -> tuple[Wording, ...]:
    return tuple(w for w in (wording(title), wording(statement)) if w.words)


def linked(threads: Iterable[str], wordings: Sequence[Wording], gaps: Sequence[GapRef]) -> list[GapRef]:
    mine = set(threads)
    return [gap for gap in gaps if (mine & gap.threads) or match_score(wordings, gap.wordings) >= MATCH_SCORE]
