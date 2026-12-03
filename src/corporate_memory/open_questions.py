from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.corporate_memory.curator_routing import (
    DomainProfile,
    GapRef,
    cluster_peers,
    domain_from_neighbours,
    domain_from_wording,
    domain_profiles,
    is_question,
    linked,
    routing_on,
)
from src.corporate_memory.curator_routing import wording as routing_wording
from src.corporate_memory.explicit_capture import prepare_statement
from src.corporate_memory.retrieval import lexical_score
from src.corporate_memory.scope import MemoryReader
from src.repositories import memory_open_questions_repo, memory_signals_repo
from src.repositories.improvement_proposals_pg import normalise_statement
from src.repositories.memory_open_questions_pg import QUESTION_ANSWERED, QUESTION_DECIDED, QUESTION_DISMISSED
from src.repositories.memory_signals_pg import ORIGIN_OPEN_QUESTION
from src.session_analysis.record import SIGNALS_PROMPT_VERSION

QUESTION_OPEN = "open"
PARAPHRASE_SCORE = 0.5
SUGGESTION_SCORE = 0.6
SUGGESTION_SHARED_WORDS = 2
SUGGESTIONS_SHOWN = 6
_NEGATION = re.compile(r"\b(?:not|no|never|without|none)\b|n't\b")
_SUGGESTION_WORD = re.compile(r"[a-z0-9]{3,}")
_SUGGESTION_STOP = frozenset(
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
        "count",
        "counts",
        "counted",
        "toward",
        "towards",
        "official",
        "officially",
    }
)
DETAIL_CONVERSATIONS = 200
SAMPLES = 3


class OpenQuestionError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass
class QuestionWording:
    question_id: str
    question_key: str
    subject: str
    status: str
    signals: int
    distinct_users: int
    conversations: int
    last_seen_at: datetime | None
    split: bool


@dataclass(frozen=True)
class Ask:
    user_id: str | None
    audience_hint: str | None
    question_key: str
    asked_at: datetime


@dataclass
class OpenQuestion:
    question_id: str
    question_key: str
    subject: str
    status: str
    reopened: bool
    signals: int
    distinct_users: int
    conversations: int
    first_seen_at: datetime | None
    last_seen_at: datetime | None
    samples: list[dict[str, Any]] = field(default_factory=list)
    decided_by: str | None = None
    decided_at: datetime | None = None
    answer_signal_id: str | None = None
    note: str | None = None
    decision_id: str | None = None
    versions: dict[str, int] = field(default_factory=dict)
    topics: list[dict[str, Any]] = field(default_factory=list)
    paraphrases: list[str] = field(default_factory=list)
    wordings: list[QuestionWording] = field(default_factory=list)
    group_id: str | None = None
    split: bool = False
    domain_id: str | None = None
    threads: list[str] = field(default_factory=list)
    suggested: list[tuple[str, str]] = field(default_factory=list)
    meaning_only: frozenset[str] = frozenset()
    suggested_domain_id: str | None = None
    suggested_domain_confident: bool = False
    is_question: bool = True
    linked_gaps: list[tuple[str, str]] = field(default_factory=list)
    asker_ids: frozenset[str] = frozenset()
    audiences: frozenset[tuple[str | None, str | None]] = frozenset()
    asks: tuple[Ask, ...] = ()
    closed_status: str | None = None

    @property
    def member_keys(self) -> list[str]:
        return [wording.question_key for wording in self.wordings]

    @property
    def routed_domain_id(self) -> str | None:
        return self.domain_id or self.suggested_domain_id


@dataclass
class OpenQuestionDetail:
    question: OpenQuestion
    conversations: list[dict[str, Any]]


@dataclass(frozen=True)
class ParaphraseCandidate:
    question_key: str
    question_id: str
    subject: str
    topic_id: str | None
    group_id: str | None = None
    split: bool = False


def group_questions(candidates: Iterable[ParaphraseCandidate]) -> list[list[ParaphraseCandidate]]:
    members = sorted(candidates, key=lambda c: c.question_key)
    parent = {c.question_key: c.question_key for c in members}
    label = {c.question_key: (None if c.split else c.group_id) for c in members}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(a: str, b: str) -> None:
        left, right = find(a), find(b)
        if left == right or (label[left] and label[right] and label[left] != label[right]):
            return
        keep, drop = min(left, right), max(left, right)
        parent[drop] = keep
        label[keep] = label[left] or label[right]

    pinned: dict[str, str] = {}
    for c in members:
        if c.group_id and not c.split:
            union(pinned.setdefault(c.group_id, c.question_key), c.question_key)

    by_topic: dict[str, list[ParaphraseCandidate]] = {}
    for c in members:
        if c.topic_id and not c.split:
            by_topic.setdefault(c.topic_id, []).append(c)
    edges: list[tuple[float, str, str]] = []
    for topic in by_topic.values():
        for i, left in enumerate(topic):
            for right in topic[i + 1 :]:
                score = lexical_score(left.subject, right.subject)
                if score >= PARAPHRASE_SCORE:
                    edges.append((-score, left.question_key, right.question_key))
    for _, a, b in sorted(edges):
        union(a, b)

    groups: dict[str, list[ParaphraseCandidate]] = {}
    for c in members:
        groups.setdefault(find(c.question_key), []).append(c)
    return list(groups.values())


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def suggestion_words(text: str) -> frozenset[str]:
    return frozenset(_stem(w) for w in _SUGGESTION_WORD.findall(text.lower()) if w not in _SUGGESTION_STOP)


def suggestion_score(a: str, b: str) -> float:
    if _negated(a) != _negated(b):
        return 0.0
    return _overlap(suggestion_words(a), suggestion_words(b))


def _negated(text: str) -> bool:
    return bool(_NEGATION.search(text.lower()))


def _overlap(left: frozenset[str], right: frozenset[str]) -> float:
    shared = len(left & right)
    if shared < SUGGESTION_SHARED_WORDS:
        return 0.0
    return shared / min(len(left), len(right))


def suggest_merges(groups: dict[str, list[str]]) -> dict[str, list[str]]:
    ids = sorted(groups)
    words = {group_id: [(_negated(text), suggestion_words(text)) for text in groups[group_id]] for group_id in ids}

    def score(left: str, right: str) -> float:
        return max(
            (_overlap(a, b) for neg_a, a in words[left] for neg_b, b in words[right] if neg_a == neg_b),
            default=0.0,
        )

    alike: dict[str, list[tuple[float, str]]] = {}
    for i, left in enumerate(ids):
        for right in ids[i + 1 :]:
            value = score(left, right)
            if value >= SUGGESTION_SCORE:
                alike.setdefault(left, []).append((-value, right))
                alike.setdefault(right, []).append((-value, left))
    return {group_id: [other for _, other in sorted(found)][:SUGGESTIONS_SHOWN] for group_id, found in alike.items()}


def group_closure(
    members: list[dict[str, Any]], signals: Iterable[dict[str, Any]]
) -> tuple[dict[str, Any] | None, bool]:
    decided = [m for m in members if m["decided_status"]]
    if not decided:
        return None, False
    latest = max(decided, key=lambda m: (m["decided_at"], m["question_id"]))
    considered: set[str] = set()
    for member in decided:
        considered.update(member["considered_threads"] or [])
    return latest, any(s["created_at"] > latest["decided_at"] and s["thread"] not in considered for s in signals)


def _subject(value: Any) -> str:
    return " ".join(str(value).split())


def _wording_of(row: dict[str, Any], split: bool) -> QuestionWording:
    reopened = bool(row["reopened"])
    return QuestionWording(
        question_id=row["question_id"],
        question_key=row["k"],
        subject=_subject(row["subject"]),
        status=row["decided_status"] if row["decided_status"] and not reopened else QUESTION_OPEN,
        signals=int(row["signals"]),
        distinct_users=int(row["distinct_users"]),
        conversations=int(row["conversations"]),
        last_seen_at=row["last_seen_at"],
        split=split,
    )


def _dominant_topics(signals: list[dict[str, Any]]) -> dict[str, str]:
    threads: dict[tuple[str, str], set[str]] = {}
    for s in signals:
        if s["topic_id"]:
            threads.setdefault((s["k"], s["topic_id"]), set()).add(s["thread"])
    best: dict[str, tuple[int, str]] = {}
    for (key, topic), seen in threads.items():
        rank = (-len(seen), topic)
        if key not in best or rank < best[key]:
            best[key] = rank
    return {key: topic for key, (_, topic) in best.items()}


def _group(
    rows: list[dict[str, Any]], signals: list[dict[str, Any]], placements: dict[str, dict[str, Any]]
) -> OpenQuestion:
    head = rows[0]
    keys = {row["k"] for row in rows}
    latest, reopened = group_closure(rows, signals)
    users = {s["user_id"] for s in signals if s["user_id"]}
    threads = sorted({s["thread"] for s in signals})
    topic_threads: dict[tuple[str, str | None], set[str]] = {}
    for s in signals:
        if s["topic_id"]:
            topic_threads.setdefault((s["topic_id"], s["topic_name"]), set()).add(s["thread"])
    versions: Counter[str] = Counter()
    for row in rows:
        versions.update({str(v): int(n) for v, n in (row.get("versions") or {}).items()})
    samples = sorted(
        (sample for row in rows for sample in row["samples"] or []),
        key=lambda s: str(s.get("conversation_end") or ""),
        reverse=True,
    )
    placed = [placements[k] for k in keys if k in placements]
    group_ids = {p["group_id"] for p in placed if p["group_id"]}
    domains = sorted(
        (p for p in placed if p["domain_id"]), key=lambda p: (p["updated_at"], p["question_key"]), reverse=True
    )
    wordings = [_wording_of(row, bool(placements.get(row["k"], {}).get("split"))) for row in rows]
    return OpenQuestion(
        question_id=head["question_id"],
        question_key=head["k"],
        subject=_subject(head["subject"]),
        status=latest["decided_status"] if latest is not None and not reopened else QUESTION_OPEN,
        reopened=latest is not None and reopened,
        signals=len(signals),
        distinct_users=len(users),
        conversations=len(threads),
        first_seen_at=min(row["first_seen_at"] for row in rows),
        last_seen_at=max(row["last_seen_at"] for row in rows),
        samples=samples[:SAMPLES],
        decided_by=latest["decided_by"] if latest else None,
        decided_at=latest["decided_at"] if latest else None,
        answer_signal_id=latest["answer_signal_id"] if latest else None,
        note=latest["note"] if latest else None,
        decision_id=latest.get("decision_id") if latest else None,
        versions=dict(versions),
        topics=[
            {"topic_id": topic_id, "topic_name": name, "conversations": len(seen)}
            for (topic_id, name), seen in sorted(topic_threads.items(), key=lambda t: (-len(t[1]), t[0][0]))
        ],
        paraphrases=sorted(v.question_id for v in wordings[1:]),
        wordings=wordings,
        group_id=min(group_ids) if group_ids else None,
        split=wordings[0].split if len(wordings) == 1 else False,
        domain_id=domains[0]["domain_id"] if domains else None,
        threads=threads,
        asker_ids=frozenset(users),
        audiences=frozenset((s.get("audience_hint"), s["user_id"]) for s in signals),
        asks=tuple(Ask(s["user_id"], s.get("audience_hint"), s["k"], s["created_at"]) for s in signals),
        closed_status=latest["decided_status"] if latest else None,
    )


def _all_groups(
    *,
    route: bool = False,
    suggestions: bool = False,
    gaps: list[GapRef] | None = None,
    profiles: list[DomainProfile] | None = None,
) -> list[OpenQuestion]:
    routed = route or gaps is not None or routing_on()
    repo = memory_open_questions_repo()
    reader = MemoryReader.organisation()
    rows = repo.questions(prompt_version=SIGNALS_PROMPT_VERSION, reader=reader)
    signals = repo.membership(prompt_version=SIGNALS_PROMPT_VERSION, reader=reader)
    placements = repo.placements(reader=reader)
    dominant = _dominant_topics(signals)
    order = {row["k"]: index for index, row in enumerate(rows)}
    by_key = {row["k"]: row for row in rows}
    signals_by_key: dict[str, list[dict[str, Any]]] = {}
    for s in signals:
        signals_by_key.setdefault(s["k"], []).append(s)
    candidates = [
        ParaphraseCandidate(
            question_key=row["k"],
            question_id=row["question_id"],
            subject=_subject(row["subject"]),
            topic_id=dominant.get(row["k"]),
            group_id=placements.get(row["k"], {}).get("group_id"),
            split=bool(placements.get(row["k"], {}).get("split")),
        )
        for row in rows
    ]
    groups = []
    for members in group_questions(candidates):
        pinned = {c.group_id for c in members if c.group_id}
        keys = sorted(
            (c.question_key for c in members),
            key=lambda k: (by_key[k]["question_id"] not in pinned, order[k]),
        )
        groups.append(
            _group(
                [by_key[k] for k in keys],
                [s for k in keys for s in signals_by_key.get(k, [])],
                placements,
            )
        )
    groups.sort(
        key=lambda g: (-g.distinct_users, -(g.last_seen_at.timestamp() if g.last_seen_at else 0), g.question_id)
    )
    flagged = _flagged_topics()
    for group in groups:
        group.topics = [{**topic, "finding_id": flagged.get(topic["topic_id"])} for topic in group.topics]
    if routed:
        _route(groups, gaps, profiles)
    else:
        groups.sort(key=lambda g: not any(topic["finding_id"] for topic in g.topics))
    if suggestions:
        _attach_suggestions(groups, clustered=routed)
    return groups


def _route(groups: list[OpenQuestion], gaps: list[GapRef] | None, profiles: list[DomainProfile] | None) -> None:
    from src.corporate_memory.source_gap_routing import open_gap_refs

    if profiles is None:
        profiles = domain_profiles()
    if gaps is None:
        gaps = open_gap_refs(profiles)
    for group in groups:
        texts = [v.subject for v in group.wordings]
        group.is_question = any(is_question(text) for text in texts)
        found = linked(group.threads, [routing_wording(text) for text in texts], gaps)
        group.linked_gaps = [(gap.gap_id, gap.title) for gap in found]
        if group.domain_id is None:
            sharing = [gap for gap in found if gap.threads & set(group.threads)]
            neighbour = domain_from_neighbours([gap.domain_ids for gap in sharing])
            group.suggested_domain_id = neighbour or domain_from_wording(texts, profiles)
            confident = domain_from_neighbours([gap.domain_ids for gap in sharing if gap.person_set])
            if confident is None:
                confident = domain_from_wording(texts, profiles, confident=True)
            group.suggested_domain_confident = (
                group.suggested_domain_id is not None and confident == group.suggested_domain_id
            )
    groups.sort(
        key=lambda g: (
            -g.distinct_users,
            -g.conversations,
            g.first_seen_at.timestamp() if g.first_seen_at else 0.0,
            g.question_id,
        )
    )


def routed_groups(gaps: list[GapRef], profiles: list[DomainProfile]) -> list[OpenQuestion]:
    return [g for g in _all_groups(gaps=gaps, profiles=profiles) if g.status == QUESTION_OPEN and g.is_question]


def _flagged_topics() -> dict[str, str]:
    from app.switches import switch_value

    if not switch_value("session_analysis"):
        return {}
    from src.repositories import session_topic_findings_repo
    from src.session_analysis.topic_findings import RECURRING_MISSING_KNOWLEDGE

    return session_topic_findings_repo().flagged_topics(RECURRING_MISSING_KNOWLEDGE)


def _vector_neighbours(eligible: dict[str, OpenQuestion]) -> dict[str, list[str]]:
    from src.corporate_memory.item_vectors import QUESTION_KIND, neighbours

    near = neighbours(QUESTION_KIND, list(eligible))
    return {
        question_id: [o for o in others if _negated(eligible[o].subject) == _negated(eligible[question_id].subject)][
            :SUGGESTIONS_SHOWN
        ]
        for question_id, others in near.items()
    }


def _attach_suggestions(groups: list[OpenQuestion], *, clustered: bool = False) -> None:
    eligible = {g.question_id: g for g in groups if g.status == QUESTION_OPEN and not any(v.split for v in g.wordings)}
    near = _vector_neighbours(eligible)
    if clustered:
        rank = {g.question_id: index for index, g in enumerate(groups)}
        peers = cluster_peers({qid: [routing_wording(v.subject) for v in g.wordings] for qid, g in eligible.items()})
        for question_id in set(peers) | set(near):
            ordered = sorted(peers.get(question_id, []), key=lambda other: rank[other])
            lexical = set(ordered)
            ordered += [other for other in near.get(question_id, []) if other not in lexical]
            eligible[question_id].suggested = [(other, eligible[other].subject) for other in ordered]
            eligible[question_id].meaning_only = frozenset(ordered) - lexical
        return
    suggested = suggest_merges({qid: [v.subject for v in g.wordings] for qid, g in eligible.items()})
    for question_id in set(suggested) | set(near):
        words = suggested.get(question_id, [])
        others = (words + [other for other in near.get(question_id, []) if other not in words])[:SUGGESTIONS_SHOWN]
        eligible[question_id].suggested = [(other, eligible[other].subject) for other in others]
        eligible[question_id].meaning_only = frozenset(others) - set(words)


def open_question_page(*, include_decided: bool, limit: int) -> tuple[list[OpenQuestion], int]:
    groups = [g for g in _all_groups(suggestions=True) if include_decided or g.status == QUESTION_OPEN]
    return groups[:limit], len(groups)


def list_open_questions(*, include_decided: bool, limit: int) -> list[OpenQuestion]:
    return open_question_page(include_decided=include_decided, limit=limit)[0]


def curated_domain_id(question: OpenQuestion, dropped: set[str]) -> str | None:
    if question.domain_id:
        return question.domain_id
    if question.suggested_domain_confident and question.question_id not in dropped:
        return question.suggested_domain_id
    return None


def list_domain_questions(domain_ids: set[str] | None, *, limit: int) -> list[OpenQuestion]:
    from src.corporate_memory.question_routing import asks_on

    routing = asks_on()
    candidates = [g for g in _all_groups(route=routing) if g.status == QUESTION_OPEN and g.is_question]
    if routing:
        from src.corporate_memory.question_inbox import dropped_suggestions

        dropped = dropped_suggestions(candidates)
        routed = [(g, curated_domain_id(g, dropped)) for g in candidates]
    else:
        routed = [(g, g.domain_id) for g in candidates]
    return [g for g, domain in routed if domain and (domain_ids is None or domain in domain_ids)][:limit]


def open_groups() -> list[OpenQuestion]:
    return [g for g in _all_groups() if g.status == QUESTION_OPEN]


def closed_groups() -> list[OpenQuestion]:
    return [g for g in _all_groups() if g.closed_status in (QUESTION_ANSWERED, QUESTION_DECIDED)]


def count_open_questions() -> int:
    from src.repositories import instance_mirror_repo

    groups = [g for g in _all_groups() if g.status == QUESTION_OPEN and g.is_question]
    own = instance_mirror_repo().own_threads([thread for g in groups for thread in g.threads])
    return sum(1 for g in groups if own & set(g.threads))


def _find(question_id: str, *, suggestions: bool = False) -> OpenQuestion:
    for group in _all_groups(suggestions=suggestions):
        if any(v.question_id == question_id for v in group.wordings):
            return group
    raise OpenQuestionError("question_not_found", 404)


def routed_open_groups() -> list[OpenQuestion]:
    return [g for g in _all_groups(route=True, suggestions=True) if g.status == QUESTION_OPEN]


def find_open_question(question_id: str) -> OpenQuestion:
    return _find(question_id)


def group_for_key(question_key: str) -> OpenQuestion | None:
    for group in _all_groups():
        if question_key in group.member_keys:
            return group
    return None


def get_open_question(question_id: str) -> OpenQuestionDetail:
    question = _find(question_id, suggestions=True)
    rows = memory_open_questions_repo().conversations(
        question.member_keys, prompt_version=SIGNALS_PROMPT_VERSION, reader=MemoryReader.organisation()
    )
    seen: set[tuple[str, str]] = set()
    conversations = []
    for row in rows:
        if (row["source"], row["thread_id"]) in seen:
            continue
        seen.add((row["source"], row["thread_id"]))
        conversations.append(
            {
                "source": row["source"],
                "thread_id": row["thread_id"],
                "conversation_end": row["conversation_end"],
                "prompt_version": int(row["prompt_version"]),
                "topic_id": row["topic_id"],
                "topic_name": row["topic_name"],
            }
        )
    return OpenQuestionDetail(question=question, conversations=conversations[:DETAIL_CONVERSATIONS])


def _pin_id(question: OpenQuestion) -> str:
    return question.group_id or question.question_id


def close_group(
    question: OpenQuestion,
    *,
    status: str,
    actor_id: str | None,
    note: str | None,
    answer_signal_id: str | None,
    decision_id: str | None = None,
    conn: Any = None,
) -> None:
    repo = memory_open_questions_repo()
    for wording in question.wordings:
        repo.decide(
            question_key=wording.question_key,
            question_id=wording.question_id,
            status=status,
            decided_by=actor_id,
            note=note,
            answer_signal_id=answer_signal_id,
            considered_threads=question.threads,
            decision_id=decision_id,
            conn=conn,
        )
    if len(question.wordings) > 1:
        repo.pin(question.member_keys, _pin_id(question), updated_by=actor_id, conn=conn)


def _close(question: OpenQuestion, **kwargs: Any) -> OpenQuestion:
    with memory_open_questions_repo().transaction() as conn:
        close_group(question, conn=conn, **kwargs)
    return _find(question.question_id)


def _answer_capture_id(question: OpenQuestion, statement: str) -> str:
    material = "\x1f".join([question.question_id, *question.threads, normalise_statement(statement)])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def answer_open_question(question_id: str, *, answer: str, actor_id: str) -> OpenQuestion:
    if not (answer or "").strip():
        raise OpenQuestionError("empty_answer", 422)
    with memory_open_questions_repo().question_lock(_find(question_id).question_id) as held:
        if not held:
            raise OpenQuestionError("question_decided", 409)
        return _answer(question_id, answer=answer, actor_id=actor_id)


def _answer(question_id: str, *, answer: str, actor_id: str) -> OpenQuestion:
    question = _find(question_id)
    if question.status != QUESTION_OPEN:
        raise OpenQuestionError("question_decided", 409)
    prepared = prepare_statement(answer)
    signal = memory_signals_repo().record_direct(
        origin=ORIGIN_OPEN_QUESTION,
        source=ORIGIN_OPEN_QUESTION,
        thread_id=question.question_id,
        capture_id=_answer_capture_id(question, prepared.statement),
        user_id=actor_id,
        subject=question.subject,
        statement=prepared.statement,
        pii_findings=prepared.pii_findings,
        confirmed_by_user=True,
    )
    if signal is None:
        raise OpenQuestionError("question_decided", 409)
    answered = _close(question, status=QUESTION_ANSWERED, actor_id=actor_id, note=None, answer_signal_id=signal["id"])
    _enqueue()
    return answered


def dismiss_open_question(question_id: str, *, actor_id: str, note: str | None) -> OpenQuestion:
    question = _find(question_id)
    if question.status == QUESTION_DECIDED:
        raise OpenQuestionError("question_decided", 409)
    return _close(question, status=QUESTION_DISMISSED, actor_id=actor_id, note=note, answer_signal_id=None)


def reopen_open_question(question_id: str) -> None:
    question = _find(question_id)
    memory_open_questions_repo().delete(question.member_keys)


def split_open_question(question_id: str, *, actor_id: str) -> OpenQuestion:
    question = _find(question_id)
    wording = next(v for v in question.wordings if v.question_id == question_id)
    repo = memory_open_questions_repo()
    rest = [v for v in question.wordings if v.question_id != question_id]
    with repo.transaction() as conn:
        repo.set_split(wording.question_key, True, updated_by=actor_id, conn=conn)
        if rest:
            repo.delete([wording.question_key], conn=conn)
        if rest and question.group_id == question_id:
            repo.pin([v.question_key for v in rest], rest[0].question_id, updated_by=actor_id, conn=conn)
    return _find(question_id)


def unsplit_open_question(question_id: str, *, actor_id: str) -> OpenQuestion:
    question = _find(question_id)
    wording = next(v for v in question.wordings if v.question_id == question_id)
    memory_open_questions_repo().set_split(wording.question_key, False, updated_by=actor_id)
    return _find(question_id)


def merge_open_questions(question_ids: list[str], *, actor_id: str) -> OpenQuestion:
    groups: dict[str, OpenQuestion] = {}
    for question_id in question_ids:
        group = _find(question_id)
        groups.setdefault(group.question_id, group)
    if len(groups) < 2:
        raise OpenQuestionError("nothing_to_merge", 422)
    ordered = sorted(groups.values(), key=lambda g: (-g.distinct_users, g.question_id))
    target = next((g for g in ordered if g.group_id), ordered[0])
    keys = [key for group in ordered for key in group.member_keys]
    domain_id = target.domain_id or next((g.domain_id for g in ordered if g.domain_id), None)
    repo = memory_open_questions_repo()
    with repo.transaction() as conn:
        repo.pin(keys, _pin_id(target), updated_by=actor_id, conn=conn)
        if domain_id:
            repo.set_domain(keys, domain_id, updated_by=actor_id, conn=conn)
    return _find(target.question_id)


def set_open_question_domain(question_id: str, *, domain_id: str | None, actor_id: str) -> OpenQuestion:
    if domain_id is not None:
        from src.repositories import memory_domains_repo

        if memory_domains_repo().get(domain_id) is None:
            raise OpenQuestionError("unknown_domain", 422)
    question = _find(question_id)
    memory_open_questions_repo().set_domain(question.member_keys, domain_id, updated_by=actor_id)
    return _find(question_id)


def confirm_suggested_domains(question_ids: list[str], *, actor_id: str) -> int:
    wanted = set(question_ids)
    groups = [g for g in _all_groups() if wanted & {v.question_id for v in g.wordings}]
    if not groups:
        raise OpenQuestionError("question_not_found", 404)
    repo = memory_open_questions_repo()
    confirmed = 0
    with repo.transaction() as conn:
        for group in groups:
            if group.domain_id is None and group.suggested_domain_id is not None:
                repo.set_domain(group.member_keys, group.suggested_domain_id, updated_by=actor_id, conn=conn)
                confirmed += 1
    return confirmed


def _enqueue() -> bool:
    from app.worker.kinds_corporate_memory import enqueue_direct_improvement

    return enqueue_direct_improvement()
