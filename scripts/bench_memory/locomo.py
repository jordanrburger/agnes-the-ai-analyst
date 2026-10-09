from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from scripts.bench_memory.items import Item, Question, Session, Turn, download_pinned

LOCOMO_URL = (
    "https://raw.githubusercontent.com/snap-research/locomo/3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376/data/locomo10.json"
)
LOCOMO_SHA256 = "79fa87e90f04081343b8c8debecb80a9a6842b76a7aa537dc9fdf651ea698ff4"
LOCOMO_FILE = "locomo10.json"

CATEGORY_NAMES = {1: "multi-hop", 2: "temporal", 3: "open-domain", 4: "single-hop", 5: "adversarial"}

RELAY_TEMPLATE = "This is my conversation with {partner} from {date}. I am {owner}."
HISTORY_TEMPLATE = "Conversation between {owner} and {partner} at {date}:"

_SESSION_KEY = re.compile(r"^session_(\d+)$")
_DATE_FORMAT = "%I:%M %p on %d %B, %Y"


def download(data_dir: Path) -> Path:
    return download_pinned(LOCOMO_URL, data_dir / LOCOMO_FILE, LOCOMO_SHA256)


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
        turns = tuple(Turn(str(t["speaker"]), _turn_text(t), str(t["dia_id"])) for t in value)
        date = datetime.strptime(date_text, _DATE_FORMAT).replace(tzinfo=UTC)
        sessions.append(Session(index, date_text, date, turns))
    return tuple(sorted(sessions, key=lambda s: (s.date, s.index)))


def _questions(sample_id: str, qa: list[dict], today: str) -> tuple[Question, ...]:
    questions = []
    for position, item in enumerate(qa):
        code = int(item["category"])
        questions.append(
            Question(
                question_id=f"{sample_id}:q{position}",
                question=str(item["question"]),
                answer=str(item.get("answer", item.get("adversarial_answer", ""))),
                kind=CATEGORY_NAMES[code],
                today=today,
                category_code=code,
                abstention=code == 5,
                evidence=tuple(str(e) for e in item.get("evidence") or ()),
            )
        )
    return tuple(questions)


def load(path: Path) -> list[Item]:
    items = []
    for sample in json.loads(path.read_text()):
        conversation = sample["conversation"]
        sample_id = str(sample["sample_id"])
        sessions = _sessions(conversation)
        today = sessions[-1].date.strftime("%d %B %Y")
        items.append(
            Item(
                dataset="locomo",
                item_id=sample_id,
                sessions=sessions,
                questions=_questions(sample_id, sample["qa"], today),
                owner=str(conversation["speaker_a"]),
                partner=str(conversation["speaker_b"]),
                relay_template=RELAY_TEMPLATE,
                history_template=HISTORY_TEMPLATE,
            )
        )
    return items


def select(items: list[Item], conversations: list[str] | str) -> list[Item]:
    if conversations == "all":
        return items
    wanted = set(conversations)
    chosen = [item for item in items if item.item_id in wanted]
    missing = wanted - {item.item_id for item in chosen}
    if missing:
        raise ValueError(f"unknown LoCoMo conversations: {sorted(missing)}")
    return chosen
