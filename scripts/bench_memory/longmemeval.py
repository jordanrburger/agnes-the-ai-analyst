from __future__ import annotations

import json
import random
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from scripts.bench_memory.items import Item, Question, Session, Turn, download_pinned

REVISION = "98d7416c24c778c2fee6e6f3006e7a073259d48f"
BASE_URL = f"https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/{REVISION}"
VARIANTS = {
    "oracle": ("longmemeval_oracle.json", "821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c"),
    "s": ("longmemeval_s_cleaned.json", "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"),
}
QUESTION_TYPES = (
    "knowledge-update",
    "multi-session",
    "single-session-assistant",
    "single-session-preference",
    "single-session-user",
    "temporal-reasoning",
)

RELAY_TEMPLATE = "This is a conversation I had with an AI assistant on {date}."
HISTORY_TEMPLATE = "Conversation with an AI assistant on {date}:"

_DATE_FORMAT = "%Y/%m/%d (%a) %H:%M"


def download(data_dir: Path, variant: str) -> Path:
    filename, sha256 = VARIANTS[variant]
    return download_pinned(f"{BASE_URL}/{filename}", data_dir / filename, sha256)


def _parse_date(text: str) -> datetime:
    return datetime.strptime(text, _DATE_FORMAT).replace(tzinfo=UTC)


def _item(raw: dict) -> Item:
    sessions = []
    for index, (date_text, turns) in enumerate(zip(raw["haystack_dates"], raw["haystack_sessions"], strict=True)):
        parsed = tuple(Turn(str(t["role"]), str(t["content"])) for t in turns)
        sessions.append(Session(index + 1, date_text, _parse_date(date_text), parsed))
    sessions.sort(key=lambda s: (s.date, s.index))
    question_id = str(raw["question_id"])
    question = Question(
        question_id=question_id,
        question=str(raw["question"]),
        answer=str(raw["answer"]),
        kind=str(raw["question_type"]),
        today=str(raw["question_date"]),
        abstention=question_id.endswith("_abs"),
        evidence=tuple(str(s) for s in raw.get("answer_session_ids") or ()),
    )
    return Item(
        dataset="longmemeval",
        item_id=question_id,
        sessions=tuple(sessions),
        questions=(question,),
        relay_template=RELAY_TEMPLATE,
        history_template=HISTORY_TEMPLATE,
    )


def load(path: Path) -> list[Item]:
    return [_item(raw) for raw in json.loads(path.read_text())]


def stratified(items: list[Item], *, per_type: int, seed: int, abstentions: bool = True) -> list[Item]:
    by_type: dict[str, list[Item]] = defaultdict(list)
    for item in sorted(items, key=lambda i: i.item_id):
        by_type[item.questions[0].kind].append(item)
    rng = random.Random(seed)
    chosen: list[Item] = []
    for kind in QUESTION_TYPES:
        pool = by_type.get(kind, [])
        abstained = [i for i in pool if i.questions[0].abstention]
        answerable = [i for i in pool if not i.questions[0].abstention]
        picked = rng.sample(abstained, min(1, len(abstained))) if abstentions else []
        picked += rng.sample(answerable, min(per_type - len(picked), len(answerable)))
        chosen.extend(sorted(picked, key=lambda i: i.item_id))
    return chosen
