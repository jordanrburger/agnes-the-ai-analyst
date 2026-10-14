from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CORPUS_ROOT = Path(__file__).resolve().parent / "cbb"
CASES = (
    "taught",
    "corrected",
    "source_gap",
    "no_signal",
    "personal",
    "contradiction",
    "multi_lesson",
    "pii",
    "instance_state",
    "restates_source",
    "unsupported_figure",
    "knowledge_missing",
    "capture_negative",
)
NO_SIGNAL_CASES = frozenset({"no_signal", "personal", "instance_state", "restates_source", "capture_negative"})
FAILURE_TAGS = ("instance_state", "restates_source", "one_off", "wrong", "duplicate")
ACTIONS = ("create", "update", "resolve_conflict", "semantic", "open_question", "none")
KINDS = ("user_taught", "user_corrected", "source_gap", "knowledge_missing")
ROUTES = ("memory_item", "annotation", "open_question", "none")


class CorpusError(Exception):
    pass


@dataclass(frozen=True)
class Company:
    users: tuple[dict, ...]
    groups: tuple[dict, ...]
    domains: tuple[str, ...]
    datasets: tuple[str, ...]
    metrics: tuple[str, ...]
    contacts: tuple[str, ...]
    glossary: tuple[dict, ...] = ()
    modeled_datasets: tuple[str, ...] = ()
    modeled_metrics: tuple[str, ...] = ()

    def user(self, email: str) -> dict | None:
        return next((u for u in self.users if u.get("email") == email), None)


@dataclass(frozen=True)
class Conversation:
    id: str
    author: str
    path: Path | None
    turns: list[dict] = field(repr=False)


@dataclass(frozen=True)
class ExpectedSignal:
    kind: str
    lesson: str | None
    rubric: int
    failure_tags: tuple[str, ...]
    action: str


@dataclass(frozen=True)
class ConversationLabel:
    conversation_id: str
    cases: tuple[str, ...]
    expected: tuple[ExpectedSignal, ...]
    seed_items: tuple[str, ...]


@dataclass(frozen=True)
class Lesson:
    id: str
    statement: str
    audience: str
    route: str
    labels: dict
    conversations: tuple[dict, ...]
    questions: tuple[dict, ...]
    tiers: tuple[str, ...]
    seed_conversations: tuple[str, ...] = ()


@dataclass(frozen=True)
class Corpus:
    company: Company
    conversations: dict[str, Conversation]
    labels: dict[str, ConversationLabel]
    lessons: dict[str, Lesson]
    seeds: dict[str, Conversation] = field(default_factory=dict)


def _yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise CorpusError(f"{path.name}: {exc}") from exc


def _company(path: Path) -> Company:
    raw = _yaml(path) or {}
    return Company(
        users=tuple(raw.get("users") or ()),
        groups=tuple(raw.get("groups") or ()),
        domains=tuple(raw.get("domains") or ()),
        datasets=tuple(raw.get("datasets") or ()),
        metrics=tuple(raw.get("metrics") or ()),
        contacts=tuple(raw.get("contacts") or ()),
        glossary=tuple(raw.get("glossary") or ()),
        modeled_datasets=tuple((raw.get("semantic_model") or {}).get("datasets") or ()),
        modeled_metrics=tuple((raw.get("semantic_model") or {}).get("metrics") or ()),
    )


def _conversation(path: Path) -> Conversation:
    try:
        turns = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except json.JSONDecodeError as exc:
        raise CorpusError(f"{path.name}: {exc}") from exc
    if not turns:
        raise CorpusError(f"{path.name}: empty conversation")
    if {t.get("sessionId") for t in turns} != {path.stem}:
        raise CorpusError(f"{path.name}: sessionId must be {path.stem!r} on every event")
    author = next((str(t.get("author") or "") for t in turns if t.get("author")), "")
    return Conversation(id=path.stem, author=author, path=path, turns=turns)


def _expected(raw: Any, where: str) -> ExpectedSignal:
    if not isinstance(raw, dict):
        raise CorpusError(f"{where}: an expected signal must be a mapping")
    kind, action = raw.get("kind"), raw.get("action")
    if kind not in KINDS or action not in ACTIONS:
        raise CorpusError(f"{where}: kind {kind!r} / action {action!r}")
    return ExpectedSignal(
        kind=kind,
        lesson=raw.get("lesson"),
        rubric=int(raw.get("rubric", 0)),
        failure_tags=tuple(raw.get("failure_tags") or ()),
        action=action,
    )


def _label(path: Path) -> ConversationLabel:
    raw = _yaml(path) or {}
    return ConversationLabel(
        conversation_id=str(raw.get("conversation") or ""),
        cases=tuple(raw.get("cases") or ()),
        expected=tuple(_expected(e, path.name) for e in raw.get("expected") or ()),
        seed_items=tuple(raw.get("seed_items") or ()),
    )


def _lesson(path: Path) -> Lesson:
    raw = _yaml(path) or {}
    return Lesson(
        id=str(raw.get("id") or path.stem),
        statement=str(raw.get("statement") or ""),
        audience=str(raw.get("audience") or "company"),
        route=str(raw.get("route") or "memory_item"),
        labels=dict(raw.get("labels") or {}),
        conversations=tuple(raw.get("conversations") or ()),
        questions=tuple(raw.get("questions") or ()),
        tiers=tuple(raw.get("tiers") or ()),
        seed_conversations=tuple(raw.get("seed_conversations") or ()),
    )


def _check_references(corpus: Corpus) -> None:
    for conversation_id, label in corpus.labels.items():
        if label.conversation_id != conversation_id:
            raise CorpusError(f"labels/{conversation_id}.yaml names {label.conversation_id!r}")
        for lesson_id in [e.lesson for e in label.expected if e.lesson] + list(label.seed_items):
            if lesson_id not in corpus.lessons:
                raise CorpusError(f"labels/{conversation_id}.yaml: unknown lesson {lesson_id}")
    for lesson in corpus.lessons.values():
        if lesson.route not in ROUTES:
            raise CorpusError(f"lessons/{lesson.id}.yaml: unknown route {lesson.route!r}")
        for ref in lesson.conversations:
            if ref.get("id") not in corpus.conversations:
                raise CorpusError(f"lessons/{lesson.id}.yaml: unknown conversation {ref.get('id')!r}")
        for seed_id in lesson.seed_conversations:
            if seed_id not in corpus.seeds:
                raise CorpusError(f"lessons/{lesson.id}.yaml: unknown seed conversation {seed_id!r}")


def load_corpus(root: Path = CORPUS_ROOT) -> Corpus:
    corpus = Corpus(
        company=_company(root / "company.yaml"),
        conversations={p.stem: _conversation(p) for p in sorted((root / "conversations").glob("*.jsonl"))},
        labels={p.stem: _label(p) for p in sorted((root / "labels").glob("*.yaml"))},
        lessons={lesson.id: lesson for lesson in (_lesson(p) for p in sorted((root / "lessons").glob("*.yaml")))},
        seeds={p.stem: _conversation(p) for p in sorted((root / "seeds").glob("*.jsonl"))},
    )
    _check_references(corpus)
    return corpus


def person_tokens(company: Company) -> frozenset[str]:
    tokens: set[str] = set()
    for user in company.users:
        tokens.update(str(user.get("name") or "").lower().split())
        tokens.add(str(user.get("email") or "").split("@")[0].lower())
    for contact in company.contacts:
        tokens.update(contact.lower().split())
    return frozenset(t for t in tokens if len(t) > 1)
