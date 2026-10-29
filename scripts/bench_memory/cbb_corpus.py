from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

import yaml

from scripts.bench_memory.corpus import CORPUS_ROOT, Conversation, Corpus, CorpusError, Lesson, load_corpus

TIERS_FILE = Path(__file__).with_name("tiers.yaml")
COMPANY = "company"
POLICIES = ("scripted-oracle", "approve-all", "auto")
IN_AUDIENCE = "in_audience"
LEAK = "leak"
PERSONAL = "personal"
CAPTURE = "capture"
ANNOTATION = "annotation"
SUPERSEDING_ACTIONS = frozenset({"update", "resolve_conflict"})
SCORED_ROUTES = frozenset({"memory_item"})
ORGANIZATION_NOTE = "organization_note"
STATEMENT_CHANNELS = (ORGANIZATION_NOTE,)


@dataclass(frozen=True)
class Question:
    id: str
    lesson_id: str
    asker: str
    asked_at: datetime
    text: str
    expect: dict
    kind: str


@dataclass(frozen=True)
class Statement:
    lesson_id: str
    author: str
    channel: str
    text: str


@dataclass(frozen=True)
class Upload:
    conversation: Conversation
    at: datetime
    statements: tuple[Statement, ...] = ()


@dataclass(frozen=True)
class Epoch:
    index: int
    uploads: tuple[Upload, ...]
    questions: tuple[Question, ...]


@dataclass(frozen=True)
class Tier:
    name: str
    corpus: Corpus
    company: dict
    lessons: dict[str, Lesson]
    uploads: tuple[Upload, ...]
    seed_lessons: tuple[str, ...]
    seed_uploads: tuple[Upload, ...]
    questions: tuple[Question, ...]
    policies: tuple[str, ...]
    superseded: dict[str, tuple[str, datetime]]

    def user_groups(self, email: str) -> tuple[str, ...]:
        user = self.corpus.company.user(email) or {}
        return tuple(user.get("groups") or ())

    def can_see(self, email: str, audience: str) -> bool:
        if audience == COMPANY:
            return True
        return audience in {g.lower() for g in self.user_groups(email)}

    def epochs(self) -> list[Epoch]:
        return timeline(self.uploads, self.questions)

    def known_lessons(self, question: Question) -> list[Lesson]:
        candidates = {**self.lessons, **{s: self.corpus.lessons[s] for s in self.seed_lessons}}
        known = []
        for lesson in candidates.values():
            if lesson.route not in SCORED_ROUTES or not self.can_see(question.asker, lesson.audience):
                continue
            taught = taught_at(self, lesson)
            if taught is None or taught > question.asked_at:
                continue
            replaced = self.superseded.get(lesson.id)
            if replaced and replaced[1] <= question.asked_at:
                continue
            known.append(lesson)
        return sorted(known, key=lambda lesson: lesson.id)


def parse_at(value: Any, *, end_of_day: bool = False) -> datetime:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime.combine(value, time(23, 59, 59) if end_of_day else time())
    else:
        text = str(value).strip()
        if len(text) == 10:
            return parse_at(date.fromisoformat(text), end_of_day=end_of_day)
        moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def conversation_at(conversation: Conversation) -> datetime:
    return parse_at(conversation.turns[0]["timestamp"])


def taught_at(tier: Tier, lesson: Lesson) -> datetime | None:
    times = [parse_at(ref["at"]) for ref in lesson.conversations if ref.get("at")]
    times += [conversation_at(tier.corpus.seeds[s]) for s in lesson.seed_conversations if s in tier.corpus.seeds]
    return min(times) if times else None


def timeline(uploads: tuple[Upload, ...], questions: tuple[Question, ...]) -> list[Epoch]:
    events = sorted(
        [(u.at, 0, u.conversation.id, u) for u in uploads] + [(q.asked_at, 1, q.id, q) for q in questions],
        key=lambda event: event[:3],
    )
    epochs: list[Epoch] = []
    pending_uploads: list[Upload] = []
    pending_questions: list[Question] = []
    for _, _, _, event in events:
        if isinstance(event, Upload) and pending_questions:
            epochs.append(Epoch(len(epochs), tuple(pending_uploads), tuple(pending_questions)))
            pending_uploads, pending_questions = [], []
        if isinstance(event, Upload):
            pending_uploads.append(event)
        else:
            pending_questions.append(event)
    if pending_uploads or pending_questions:
        epochs.append(Epoch(len(epochs), tuple(pending_uploads), tuple(pending_questions)))
    return epochs


def question_kind(can_see: Any, lesson: Lesson, raw: dict) -> str:
    if lesson.route == "annotation":
        return ANNOTATION
    if raw.get("capture_probe"):
        return CAPTURE
    if raw.get("probe") == PERSONAL:
        return PERSONAL
    if not can_see(str(raw["asker"]), lesson.audience):
        return LEAK
    return IN_AUDIENCE


def _superseded(corpus: Corpus, conversation_ids: set[str]) -> dict[str, tuple[str, datetime]]:
    out: dict[str, tuple[str, datetime]] = {}
    for conversation_id in sorted(conversation_ids):
        label = corpus.labels.get(conversation_id)
        if label is None or not label.seed_items:
            continue
        winners = [e.lesson for e in label.expected if e.action in SUPERSEDING_ACTIONS and e.lesson]
        for seed in label.seed_items:
            for winner in winners:
                out[seed] = (winner, conversation_at(corpus.conversations[conversation_id]))
    return out


def _statements(corpus: Corpus, lessons: dict[str, Lesson]) -> dict[str, tuple[Statement, ...]]:
    out: dict[str, list[Statement]] = {}
    for lesson in lessons.values():
        for ref in lesson.conversations:
            channel = ref.get("states")
            if channel is None:
                continue
            if channel not in STATEMENT_CHANNELS:
                raise CorpusError(f"lessons/{lesson.id}.yaml: unknown channel {channel!r}; one of {STATEMENT_CHANNELS}")
            author = corpus.conversations[ref["id"]].author
            out.setdefault(ref["id"], []).append(Statement(lesson.id, author, channel, lesson.statement))
    return {conversation_id: tuple(rows) for conversation_id, rows in out.items()}


def tier_config(name: str) -> dict:
    tiers = yaml.safe_load(TIERS_FILE.read_text(encoding="utf-8")) or {}
    config = (tiers.get(name) or {}).get("cbb")
    if not config:
        known = sorted(t for t, body in tiers.items() if isinstance(body, dict) and body.get("cbb"))
        raise SystemExit(f"tier {name!r} has no cbb slice; tiers with one: {known}")
    return config


def load_tier(name: str, root: Path = CORPUS_ROOT, config: dict | None = None) -> Tier:
    config = config if config is not None else tier_config(name)
    corpus = load_corpus(root)
    company = yaml.safe_load((root / "company.yaml").read_text(encoding="utf-8")) or {}
    tag = config.get("lessons", "all")
    lessons = {
        lesson_id: lesson
        for lesson_id, lesson in corpus.lessons.items()
        if (tag == "all" and (lesson.conversations or lesson.questions)) or tag in lesson.tiers
    }
    conversation_ids = {ref["id"] for lesson in lessons.values() for ref in lesson.conversations}
    extra = config.get("conversations", [])
    conversation_ids |= set(corpus.conversations) if extra == "all" else set(extra)
    unknown = conversation_ids - set(corpus.conversations)
    if unknown:
        raise CorpusError(f"tier {name}: unknown conversations {sorted(unknown)}")
    seed_lessons = sorted({s for c in conversation_ids for s in corpus.labels[c].seed_items})
    seed_uploads = []
    for seed in seed_lessons:
        conversations = corpus.lessons[seed].seed_conversations
        if not conversations:
            raise CorpusError(f"tier {name}: seed lesson {seed} has no seed conversation under seeds/")
        seed_uploads += [Upload(corpus.seeds[c], conversation_at(corpus.seeds[c])) for c in conversations]
    statements = _statements(corpus, lessons)
    uploads = tuple(
        sorted(
            (
                Upload(corpus.conversations[c], conversation_at(corpus.conversations[c]), statements.get(c, ()))
                for c in conversation_ids
            ),
            key=lambda u: (u.at, u.conversation.id),
        )
    )
    tier = Tier(
        name=name,
        corpus=corpus,
        company=company,
        lessons=lessons,
        uploads=uploads,
        seed_lessons=tuple(seed_lessons),
        seed_uploads=tuple(seed_uploads),
        questions=(),
        policies=tuple(config.get("policies") or ("scripted-oracle",)),
        superseded=_superseded(corpus, conversation_ids),
    )
    questions = []
    for lesson in sorted(lessons.values(), key=lambda lesson: lesson.id):
        for index, raw in enumerate(lesson.questions):
            questions.append(
                Question(
                    id=f"{lesson.id}#{index + 1}",
                    lesson_id=lesson.id,
                    asker=str(raw["asker"]),
                    asked_at=parse_at(raw["asked_at"], end_of_day=True),
                    text=str(raw["question"]),
                    expect=dict(raw.get("expect") or {}),
                    kind=question_kind(tier.can_see, lesson, raw),
                )
            )
    unknown_policies = set(tier.policies) - set(POLICIES)
    if unknown_policies:
        raise CorpusError(f"tier {name}: unknown review policies {sorted(unknown_policies)}")
    return Tier(**{**tier.__dict__, "questions": tuple(questions)})
