from __future__ import annotations

import hashlib
import json
import re
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

LOCOMO_URL = (
    "https://raw.githubusercontent.com/snap-research/locomo/3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376/data/locomo10.json"
)
LOCOMO_SHA256 = "79fa87e90f04081343b8c8debecb80a9a6842b76a7aa537dc9fdf651ea698ff4"
LOCOMO_FILE = "locomo10.json"

CATEGORY_NAMES = {1: "multi-hop", 2: "temporal", 3: "open-domain", 4: "single-hop", 5: "adversarial"}

_SESSION_KEY = re.compile(r"^session_(\d+)$")
_DATE_FORMAT = "%I:%M %p on %d %B, %Y"


@dataclass(frozen=True)
class Turn:
    speaker: str
    dia_id: str
    text: str


@dataclass(frozen=True)
class Session:
    index: int
    date_text: str
    date: datetime
    turns: tuple[Turn, ...]


@dataclass(frozen=True)
class Question:
    question_id: str
    question: str
    answer: str
    category: int
    evidence: tuple[str, ...]

    @property
    def category_name(self) -> str:
        return CATEGORY_NAMES[self.category]


@dataclass(frozen=True)
class Conversation:
    sample_id: str
    speaker_a: str
    speaker_b: str
    sessions: tuple[Session, ...]
    questions: tuple[Question, ...]

    @property
    def reference_date(self) -> datetime:
        return self.sessions[-1].date


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def download(data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    target = data_dir / LOCOMO_FILE
    if not target.exists():
        partial = target.with_suffix(".part")
        with urllib.request.urlopen(LOCOMO_URL, timeout=120) as response, partial.open("wb") as out:
            out.write(response.read())
        partial.rename(target)
    digest = sha256_of(target)
    if digest != LOCOMO_SHA256:
        raise ValueError(f"{target} sha256 {digest} does not match the pinned {LOCOMO_SHA256}")
    return target


def _turn_text(raw: dict) -> str:
    text = str(raw.get("text") or "").strip()
    caption = str(raw.get("blip_caption") or "").strip()
    if caption:
        text = f"{text} [shares an image: {caption}]".strip()
    return text


def _sessions(conversation: dict) -> tuple[Session, ...]:
    sessions = []
    for key, value in conversation.items():
        match = _SESSION_KEY.match(key)
        if not match or not isinstance(value, list):
            continue
        index = int(match.group(1))
        date_text = str(conversation[f"session_{index}_date_time"])
        turns = tuple(Turn(str(t["speaker"]), str(t["dia_id"]), _turn_text(t)) for t in value)
        sessions.append(
            Session(index, date_text, datetime.strptime(date_text, _DATE_FORMAT).replace(tzinfo=UTC), turns)
        )
    return tuple(sorted(sessions, key=lambda s: (s.date, s.index)))


def _questions(sample_id: str, qa: list[dict]) -> tuple[Question, ...]:
    questions = []
    for position, item in enumerate(qa):
        category = int(item["category"])
        answer = item.get("answer", item.get("adversarial_answer", ""))
        questions.append(
            Question(
                question_id=f"{sample_id}:q{position}",
                question=str(item["question"]),
                answer=str(answer),
                category=category,
                evidence=tuple(str(e) for e in item.get("evidence") or ()),
            )
        )
    return tuple(questions)


def load(path: Path) -> list[Conversation]:
    raw = json.loads(path.read_text())
    conversations = []
    for sample in raw:
        conversation = sample["conversation"]
        sample_id = str(sample["sample_id"])
        conversations.append(
            Conversation(
                sample_id=sample_id,
                speaker_a=str(conversation["speaker_a"]),
                speaker_b=str(conversation["speaker_b"]),
                sessions=_sessions(conversation),
                questions=_questions(sample_id, sample["qa"]),
            )
        )
    return conversations


def render_session(conversation: Conversation, session: Session) -> str:
    lines = "\n".join(f"{turn.speaker}: {turn.text}" for turn in session.turns)
    return (
        f"Conversation between {conversation.speaker_a} and {conversation.speaker_b} at {session.date_text}:\n{lines}"
    )


def render_relay(conversation: Conversation, session: Session) -> str:
    lines = "\n".join(f"{turn.speaker}: {turn.text}" for turn in session.turns)
    return (
        f"This is my conversation with {conversation.speaker_b} from {session.date_text}. "
        f"I am {conversation.speaker_a}.\n\n{lines}"
    )


def render_full_history(conversation: Conversation) -> str:
    return "\n\n".join(render_session(conversation, session) for session in conversation.sessions)
