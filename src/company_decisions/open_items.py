from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import lru_cache
from typing import Any

TWO_ANSWERS = "two_answers"
RULE_VS_DEFINITION = "rule_vs_definition"
NOT_CONFIRMED = "not_confirmed"
KINDS = (TWO_ANSWERS, RULE_VS_DEFINITION, NOT_CONFIRMED)
UNCONFIRMED = ("unverified", "failing")
MATCH_TERM = "term"
MATCH_EMBEDDING = "embedding"
MATCH_LEXICAL = "lexical"
SAME_TOPIC_LEXICAL = 0.3
STATEMENT_MAX = 600
AUTOPILOT = "brain_autopilot"

_DEFINING = (
    r"(?:compute|computes|computed|calculate|calculates|calculated|count|counts|counted|define|defines|defined|"
    r"measure|measures|measured|derive|derives|derived)\s+(?:the\s+)?{t}\b",
    r"\b{t}(?:\s*\([^)]{{0,80}}\))?\s+(?:=|means|equals|"
    r"(?:is|are|should be|must be)\s+(?:computed|calculated|defined|measured|counted|derived|taken|based|"
    r"the sum|the total|equal))",
    r"\b{t}(?:\s*\([^)]{{0,80}}\))?\s+(?:source|definition|formula|calculation)\b",
    r"\b(?:definition|formula|source|calculation)\s+(?:of|for)\s+(?:the\s+)?{t}\b",
)


@dataclass(frozen=True)
class Reading:
    label: str
    statement: str
    source: str


@dataclass(frozen=True)
class OpenItem:
    key: str
    kind: str
    subject: str
    question: str
    readings: tuple[Reading, ...]
    terms: tuple[str, ...] = ()
    domain_id: str | None = None
    item_ids: tuple[str, ...] = ()
    names: tuple[str, ...] = ()
    proposal_id: str | None = None
    author_ids: frozenset[str] = field(default_factory=frozenset)
    waits_for_review: bool = False
    domain_ids: tuple[str, ...] = ()
    expected_statement: str | None = None
    sides: tuple[tuple[str, frozenset[str]], ...] = ()
    owner_ids: frozenset[str] = field(default_factory=frozenset)
    link_key: str | None = None

    @property
    def public_id(self) -> str:
        return public_id(self.link_key or self.key)

    @property
    def mentions(self) -> tuple[str, ...]:
        return self.names or self.terms

    @property
    def parties(self) -> frozenset[str]:
        return self.owner_ids.union(*(people for _, people in self.sides))


@dataclass(frozen=True)
class Definition:
    term: str
    text: str
    source: str
    variants: frozenset[str]
    metric_id: str | None = None


def autopilot() -> bool:
    from app.switches import switch_value

    return bool(switch_value(AUTOPILOT))


def public_id(key: str) -> str:
    return "oi_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def _short(text: Any) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= STATEMENT_MAX else value[: STATEMENT_MAX - 1].rstrip() + "…"


def _fold(text: str) -> str:
    return " ".join(text.casefold().split())


def _full(text: Any) -> str:
    return " ".join(str(text or "").split())


def _digest(text: str) -> str:
    return hashlib.sha1(_fold(text).encode("utf-8")).hexdigest()[:10]


def _domains(values: Any) -> tuple[str, ...]:
    return tuple(str(d) for d in values or [] if d)


def _organisation_wide(item: Mapping[str, Any]) -> bool:
    return str(item.get("scope") or "all") == "all"


@lru_cache(maxsize=8192)
def term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(r"(?<![\w])" + re.escape(_fold(term)) + r"(?![\w])")


@lru_cache(maxsize=8192)
def _defining_patterns(term: str) -> tuple[re.Pattern[str], ...]:
    escaped = re.escape(_fold(term))
    return tuple(re.compile(pattern.format(t=escaped)) for pattern in _DEFINING)


def names_term(text: str, term: str) -> bool:
    if not term:
        return False
    folded = _fold(text)
    return _fold(term) in folded and term_pattern(term).search(folded) is not None


_CALCULATION = re.compile(
    r"(?:multipl\w*|times|×|\*|divided|minus|plus|sum of|average of|comput\w*|calculat\w*|derived|"
    r"taken from|based on|(?<![<>!])=|formula|definition|defined as|counted as|count only|excluding|including)"
)


def _defined_in(text: str, term: str) -> bool:
    folded = _fold(text)
    if _fold(term) not in folded:
        return False
    if any(pattern.search(folded) for pattern in _defining_patterns(term)):
        return True
    for part in re.split(r"(?<=[.;!?])\s+", folded):
        label = re.match(r"\W*" + re.escape(_fold(term)) + r"\s*:", part)
        if (
            label is not None
            and _FORMULA.search(_LINK.sub(" ", _MARKDOWN_LINK.sub(r"\1", part[label.end() :]))) is not None
        ):
            return True
    return False


_MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\S+://\S+|\bwww\.\S+")
_FORMULA = re.compile(
    r"\b(?:divided by|multiplied by|times|minus|plus|sum of|average of|ratio of|share of|percentage of"
    r"|count only|counted as|calculated as|computed as|defined as|equals|means)\b"
    r"|[\w)](?:\s*[+/×÷*=]\s*|\s+-\s+)[\w(]|^\s*="
)


def defines_term(text: str, term: str) -> bool:
    folded = _fold(text)
    if _fold(term) not in folded:
        return False
    if any(pattern.search(folded) for pattern in _defining_patterns(term)):
        return True
    named = term_pattern(term)
    for part in re.split(r"(?<=[.;!?])\s+", folded):
        hit = named.search(part)
        cue = _CALCULATION.search(part, hit.end()) if hit else None
        if cue is not None:
            return True
    return False


def _readable_metrics(user: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    from src.repositories import metric_repo

    rows = list(metric_repo().list())
    if user is None:
        return rows
    from app.api.metrics import _first_inaccessible_table
    from src.rbac import get_accessible_tables

    accessible = get_accessible_tables(dict(user))
    allowed = None if accessible is None else set(accessible)
    return [row for row in rows if _first_inaccessible_table(row, allowed) is None]


def load_definitions(user: Mapping[str, Any] | None = None) -> list[Definition]:
    from src.repositories import glossary_repo

    found: dict[str, Definition] = {}
    for row in glossary_repo().list(limit=1000):
        term = str(row.get("term") or "").strip()
        text = _full(row.get("definition"))
        if term and text:
            found.setdefault(_fold(term), Definition(term, text, f"Glossary: {term}", frozenset({_fold(term)})))
    for row in _readable_metrics(user):
        name = str(row.get("display_name") or row.get("name") or "").strip()
        text = _full(row.get("description"))
        if not name or not text:
            continue
        variants = {_fold(v) for v in (row.get("name"), row.get("display_name"), *(row.get("synonyms") or [])) if v}
        key = _fold(name)
        if key not in found:
            found[key] = Definition(
                name,
                text,
                f"Metric: {row.get('name') or name}",
                frozenset(variants),
                str(row["id"]) if row.get("id") else None,
            )
    return list(found.values())


def _named(text: str, definitions: Sequence[Definition]) -> tuple[str, ...]:
    return tuple(sorted({v for d in definitions for v in d.variants if names_term(text, v)}))


def _topic(subject: str, statements: Sequence[str], definitions: Sequence[Definition]) -> tuple[str, ...]:
    defined = {v for d in definitions for v in d.variants for s in statements if _defined_in(s, v)}
    return tuple(sorted(set(_named(subject, definitions)) | defined))


def _support_source(item: Mapping[str, Any], support: int) -> str:
    people = "1 person" if support == 1 else f"{support} people"
    when = item.get("updated_at")
    month = when.strftime("%b %Y") if isinstance(when, datetime) else ""
    return f"Learned from {people}" + (f", {month}" if month else "")


def _clash_items(
    items: Sequence[Mapping[str, Any]],
    definitions: Sequence[Definition],
    support: Mapping[str, int],
    teachers: Mapping[str, frozenset[str]],
) -> list[OpenItem]:
    out: list[OpenItem] = []
    for item in items:
        text = f"{item.get('title') or ''}. {item.get('statement') or ''}"
        for definition in definitions:
            term = next((v for v in sorted(definition.variants, key=len, reverse=True) if defines_term(text, v)), None)
            if term is None:
                continue
            statement = _full(item.get("statement"))
            if _fold(statement) == _fold(definition.text):
                continue
            out.append(
                OpenItem(
                    key=f"clash:{item['id']}:r{item.get('revision') or 1}:{_fold(definition.term)}",
                    kind=RULE_VS_DEFINITION,
                    subject=f"How to count {definition.term}",
                    question=f"Agnes knows two ways to count {definition.term}. Which is right?",
                    readings=(
                        Reading("A", definition.text, f"Company definition. {definition.source}"),
                        Reading("B", statement, _support_source(item, support.get(str(item["id"]), 1))),
                    ),
                    terms=tuple(sorted(definition.variants)),
                    domain_id=(item.get("domain_ids") or [None])[0],
                    item_ids=(str(item["id"]),),
                    author_ids=teachers.get(str(item["id"]), frozenset()),
                    domain_ids=_domains(item.get("domain_ids")),
                    sides=(("A", frozenset()), ("B", teachers.get(str(item["id"]), frozenset()))),
                )
            )
            break
    return out


def _unconfirmed_items(
    items: Sequence[Mapping[str, Any]], definitions: Sequence[Definition], teachers: Mapping[str, frozenset[str]]
) -> list[OpenItem]:
    out: list[OpenItem] = []
    for item in items:
        if item.get("verification") not in UNCONFIRMED:
            continue
        text = f"{item.get('title') or ''}. {item.get('statement') or ''}"
        statement = _short(item.get("statement"))
        subject = _short(item.get("title") or statement)
        out.append(
            OpenItem(
                key=f"unconfirmed:{item['id']}:r{item.get('revision') or 1}:{item.get('verification')}",
                kind=NOT_CONFIRMED,
                subject=subject,
                question=f"Agnes uses a fact nobody has confirmed: “{statement}” Is it right?",
                readings=(
                    Reading("yes", "Yes, it's right", ""),
                    Reading("no", "No, it's wrong", ""),
                ),
                terms=_topic(subject, [_full(item.get("statement"))], definitions),
                names=_named(text, definitions),
                domain_id=(item.get("domain_ids") or [None])[0],
                item_ids=(str(item["id"]),),
                author_ids=teachers.get(str(item["id"]), frozenset()),
                domain_ids=_domains(item.get("domain_ids")),
            )
        )
    return out


def _proposal_authors(proposal: Mapping[str, Any]) -> frozenset[str]:
    people = {str(p) for p in proposal.get("evidence_people") or [] if p}
    if proposal.get("created_by"):
        people.add(str(proposal["created_by"]))
    for row in proposal.get("evidence") or []:
        if row.get("user_id"):
            people.add(str(row["user_id"]))
    return frozenset(people)


def _revisions(current: Sequence[Mapping[str, Any]]) -> str:
    if not autopilot():
        return ""
    return ":" + ".".join(f"{i['id']}r{i.get('revision') or 1}" for i in current)


def _conflicts(
    proposals: Sequence[Mapping[str, Any]],
    items_by_id: Mapping[str, Mapping[str, Any]],
    definitions: Sequence[Definition],
    teachers: Mapping[str, frozenset[str]],
) -> list[OpenItem]:
    out: list[OpenItem] = []
    for proposal in proposals:
        payload = proposal.get("payload") or {}
        targets = [str(i) for i in payload.get("conflict_item_ids") or [] if i]
        if proposal.get("action") == "resolve_conflict" and proposal.get("target_id"):
            targets.insert(0, str(proposal["target_id"]))
        current = [items_by_id[i] for i in dict.fromkeys(targets) if i in items_by_id]
        if not current:
            continue
        newer = _full(payload.get("statement") or proposal.get("statement"))
        subject = _short(payload.get("title") or current[0].get("title") or newer)
        readings = [Reading("A", _full(current[0].get("statement")), "In the Brain now")]
        readings.append(Reading("B", newer, "New statement"))
        current_people = frozenset().union(*(teachers.get(str(i["id"]), frozenset()) for i in current))
        out.append(
            OpenItem(
                key=f"conflict:{proposal['id']}:{_digest(newer)}{_revisions(current)}",
                link_key=f"conflict:{proposal['id']}:{_digest(newer)}",
                kind=TWO_ANSWERS,
                subject=subject,
                question=f"Agnes has two answers about {subject}. Which is right?",
                readings=tuple(readings),
                terms=_topic(subject, [_full(current[0].get("statement")), newer], definitions),
                names=_named(f"{subject}. {newer}", definitions),
                domain_id=(payload.get("domain_ids") or [None])[0],
                item_ids=tuple(str(i["id"]) for i in current),
                proposal_id=str(proposal["id"]),
                author_ids=_proposal_authors(proposal).union(
                    *(teachers.get(str(i["id"]), frozenset()) for i in current)
                ),
                domain_ids=_domains(payload.get("domain_ids")),
                expected_statement=newer,
                sides=(("A", current_people), ("B", _proposal_authors(proposal))),
            )
        )
    return out


def _definition_of(terms: Sequence[str], definitions: Sequence[Definition]) -> Definition | None:
    wanted = {_fold(t) for t in terms}
    return next((d for d in definitions if d.variants & wanted or _fold(d.term) in wanted), None)


def _held_for_definitions(proposals: Sequence[Mapping[str, Any]], definitions: Sequence[Definition]) -> list[OpenItem]:
    out: list[OpenItem] = []
    for proposal in proposals:
        payload = proposal.get("payload") or {}
        named = [str(t) for t in payload.get("defined_terms") or []]
        if not named or payload.get("conflict_item_ids") or proposal.get("action") not in ("create", "update"):
            continue
        definition = _definition_of(named, definitions)
        statement = _full(payload.get("statement") or proposal.get("statement"))
        if definition is None or not statement or _fold(statement) == _fold(definition.text):
            continue
        people = int(proposal.get("support_distinct_users") or 1)
        out.append(
            OpenItem(
                key=f"held:{proposal['id']}:{_fold(definition.term)}:{_digest(statement)}",
                kind=RULE_VS_DEFINITION,
                subject=f"How to count {definition.term}",
                question=f"Agnes knows two ways to count {definition.term}. Which is right?",
                readings=(
                    Reading("A", definition.text, f"Company definition. {definition.source}"),
                    Reading(
                        "B", statement, f"Taught by {people} {'person' if people == 1 else 'people'}, not approved yet"
                    ),
                ),
                terms=tuple(sorted(definition.variants | {_fold(t) for t in named})),
                domain_id=(payload.get("domain_ids") or [None])[0],
                proposal_id=str(proposal["id"]),
                author_ids=_proposal_authors(proposal),
                waits_for_review=True,
                domain_ids=_domains(payload.get("domain_ids")),
                expected_statement=statement,
                sides=(("A", frozenset()), ("B", _proposal_authors(proposal))),
            )
        )
    return out


def _waiting_reviews(proposals: Sequence[Mapping[str, Any]], definitions: Sequence[Definition]) -> list[OpenItem]:
    out: list[OpenItem] = []
    for proposal in proposals:
        payload = proposal.get("payload") or {}
        if payload.get("conflict_item_ids") or proposal.get("action") not in ("create", "update"):
            continue
        statement = _full(payload.get("statement") or proposal.get("statement"))
        if not statement:
            continue
        subject = _short(payload.get("title") or statement)
        out.append(
            OpenItem(
                key=f"waiting:{proposal['id']}:{_digest(statement)}",
                kind=NOT_CONFIRMED,
                subject=subject,
                question=f"A colleague taught Agnes: “{_short(statement)}” Is it right?",
                readings=(Reading("yes", "Yes, it's right", ""), Reading("no", "No, it's wrong", "")),
                terms=_topic(subject, [statement], definitions),
                names=_named(f"{subject}. {statement}", definitions),
                domain_id=(payload.get("domain_ids") or [None])[0],
                proposal_id=str(proposal["id"]),
                author_ids=_proposal_authors(proposal),
                waits_for_review=True,
                domain_ids=_domains(payload.get("domain_ids")),
                expected_statement=statement,
            )
        )
    return out


def approval_policy() -> str:
    from app.instance_config import get_memory_config

    return str((get_memory_config() or {}).get("approval_policy") or "review")


def _open_memory_proposals() -> list[dict[str, Any]]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    repo = improvement_proposals_repo()
    reader = MemoryReader.organisation()
    rows: list[dict[str, Any]] = []
    for status in OPEN_STATUSES:
        rows.extend(repo.list(status=status, limit=500, reader=reader))
    out = []
    for row in rows:
        full = repo.get(str(row["id"]), reader=reader) or row
        out.append(dict(full))
    return out


def _company_proposal(proposal: Mapping[str, Any]) -> bool:
    payload = proposal.get("payload") or {}
    return payload.get("admin_only") is not True and (proposal.get("scope") or payload.get("scope") or "all") == "all"


def _reaches_proposal(proposal: Mapping[str, Any], user_id: str, domain_ids: frozenset[str] | None) -> bool:
    payload = proposal.get("payload") or {}
    if not _company_proposal(proposal):
        return False
    domains = [str(d) for d in payload.get("domain_ids") or []]
    if domain_ids is not None and domains and not set(domains) & domain_ids:
        return False
    return user_id not in _proposal_authors(proposal)


def _screened(item: OpenItem, people: Any) -> bool:
    from src.corporate_memory.question_screen import blocked_by

    return blocked_by([item.subject, *(r.statement for r in item.readings)], people) is None


def _is_conflict_proposal(proposal: Mapping[str, Any]) -> bool:
    return (
        bool((proposal.get("payload") or {}).get("conflict_item_ids")) or proposal.get("action") == "resolve_conflict"
    )


def _put_to_people(proposal: Mapping[str, Any]) -> bool:
    from src.corporate_memory.conflict_reports import SCREENED_KEY

    return not autopilot() or bool((proposal.get("payload") or {}).get(SCREENED_KEY))


def metric_owner_ids(terms: Iterable[str], definitions: Sequence[Definition]) -> frozenset[str]:
    from src.semantic.metric_owner_routes import live_owners

    wanted = {_fold(t) for t in terms}
    metrics = {d.metric_id for d in definitions if d.metric_id and (d.variants & wanted or _fold(d.term) in wanted)}
    if not metrics:
        return frozenset()
    owners = live_owners()
    return frozenset(owners[m] for m in metrics if m in owners)


def _persons(user_ids: Iterable[str], known: dict[str, bool]) -> frozenset[str]:
    from src.repositories import users_repo
    from src.service_accounts import is_person

    for user_id in user_ids:
        if user_id not in known:
            row = users_repo().get_by_id(user_id)
            known[user_id] = bool(row) and is_person(row) and row.get("active", True) is not False
    return frozenset(u for u in user_ids if known[u])


def _with_owners(found: Sequence[OpenItem], definitions: Sequence[Definition]) -> list[OpenItem]:
    known: dict[str, bool] = {}
    return [
        replace(
            item,
            owner_ids=metric_owner_ids(item.mentions, definitions),
            sides=tuple((label, _persons(people, known)) for label, people in item.sides),
        )
        for item in found
    ]


def _found(
    visible: Sequence[Mapping[str, Any]],
    proposals: Sequence[Mapping[str, Any]],
    definitions: Sequence[Definition],
    *,
    unconfirmed: bool,
) -> list[OpenItem]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo

    items_by_id = {str(i["id"]): i for i in visible}
    support = memory_items_repo().support_counts(list(items_by_id), reader=MemoryReader.organisation())
    teachers = memory_items_repo().teachers(list(items_by_id), reader=MemoryReader.organisation())
    found = _conflicts([p for p in proposals if _is_conflict_proposal(p) and _put_to_people(p)], items_by_id, definitions, teachers)
    disputed = {i for item in found for i in item.item_ids}
    calm = [i for i in visible if str(i["id"]) not in disputed]
    found += _clash_items(calm, definitions, support, teachers)
    clashed = {i for item in found for i in item.item_ids}
    if unconfirmed:
        found += _unconfirmed_items([i for i in calm if str(i["id"]) not in clashed], definitions, teachers)
    held = _held_for_definitions(proposals, definitions)
    found += held
    if unconfirmed and approval_policy() != "auto":
        held_ids = {i.proposal_id for i in held}
        found += _waiting_reviews([p for p in proposals if str(p["id"]) not in held_ids], definitions)
    return found


def _readable_proposals(audience: Any, proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from src.corporate_memory.proposal_dependencies import readable_candidates

    rows = [{"proposal_id": str(p["id"])} for p in proposals]
    readable = {str(r["proposal_id"]) for r in readable_candidates(audience.scope, rows)}
    return [p for p in proposals if str(p["id"]) in readable]


def collect(user: Mapping[str, Any], *, settled_keys: Iterable[str] = (), parties_only: bool = True) -> list[OpenItem]:
    from src.corporate_memory.delivery import audience_for, select_items
    from src.corporate_memory.question_screen import load_people

    user_id = str(user["id"])
    audience = audience_for(dict(user))
    visible = [i for i in select_items(audience) if _organisation_wide(i)]
    definitions = load_definitions(user)
    done = set(settled_keys)
    people = load_people()
    if autopilot():
        proposals = _readable_proposals(audience, [p for p in _open_memory_proposals() if _company_proposal(p)])
        found = _with_owners(_found(visible, proposals, definitions, unconfirmed=False), definitions)
        return [
            item
            for item in found
            if item.key not in done and (user_id in item.parties or not parties_only) and _screened(item, people)
        ]
    proposals = [p for p in _open_memory_proposals() if _reaches_proposal(p, user_id, audience.domain_ids)]
    found = _found(visible, proposals, definitions, unconfirmed=True)
    return [
        item for item in found if item.key not in done and user_id not in item.author_ids and _screened(item, people)
    ]


def conflict_for_proposal(proposal_id: str) -> OpenItem | None:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo, memory_items_repo

    reader = MemoryReader.organisation()
    proposal = improvement_proposals_repo().get(proposal_id, reader=reader)
    if (
        proposal is None
        or not _company_proposal(proposal)
        or not _is_conflict_proposal(proposal)
        or not _put_to_people(proposal)
    ):
        return None
    payload = proposal.get("payload") or {}
    targets = [str(i) for i in payload.get("conflict_item_ids") or [] if i]
    if proposal.get("target_id"):
        targets.append(str(proposal["target_id"]))
    items = memory_items_repo()
    rows = [items.get(i, reader=reader) for i in dict.fromkeys(targets)]
    visible = [dict(r) for r in rows if r and r.get("status") == "active" and _organisation_wide(r)]
    definitions = load_definitions(None)
    teachers = items.teachers([str(i["id"]) for i in visible], reader=reader)
    found = _conflicts([dict(proposal)], {str(i["id"]): i for i in visible}, definitions, teachers)
    return _with_owners(found, definitions)[0] if found else None


def match(
    text: str,
    items: Sequence[OpenItem],
    *,
    embed: Callable[[list[str]], list[list[float]] | None] | None = None,
) -> tuple[OpenItem, str] | None:
    folded = _fold(text)
    if not folded or not items:
        return None
    for item in items:
        if any(names_term(folded, term) for term in item.terms):
            return item, MATCH_TERM
    if embed is not None:
        vectors = embed([folded, *(item.subject for item in items)])
        if vectors and len(vectors) == len(items) + 1:
            query = vectors[0]
            scored = [
                (sum(a * b for a, b in zip(query, v, strict=False)), item)
                for v, item in zip(vectors[1:], items, strict=True)
            ]
            best = max(scored, key=lambda pair: pair[0])
            from src.ingest.embeddings import builtin_same_topic_cosine

            return (best[1], MATCH_EMBEDDING) if best[0] >= builtin_same_topic_cosine() else None
    from src.corporate_memory.retrieval import lexical_score

    score, best_item = max(((lexical_score(folded, item.subject), item) for item in items), key=lambda pair: pair[0])
    return (best_item, MATCH_LEXICAL) if score >= SAME_TOPIC_LEXICAL else None
