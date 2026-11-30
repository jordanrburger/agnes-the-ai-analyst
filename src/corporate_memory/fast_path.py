from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from src.session_analysis.record import ConversationRecord

HEADS_DIR = Path(__file__).with_name("fast_path_heads")
USER_CHARS = 2500
PREV_CHARS = 1200
SKIPPED_NO_HEAD = "no_head"
SKIPPED_MODEL_MISMATCH = "model_mismatch"
SKIPPED_NO_EMBEDDINGS = "no_embeddings"


@dataclass(frozen=True)
class Window:
    turn_index: int
    user: str
    prev: str


@dataclass(frozen=True)
class Head:
    model: str
    version: str
    weights: tuple[float, ...]
    bias: float
    cutoffs: dict[float, float]

    def cutoff(self, catch_target: float) -> float:
        targets = sorted(self.cutoffs)
        reached = [t for t in targets if t >= catch_target]
        return self.cutoffs[reached[0] if reached else targets[-1]]

    def probability(self, user: list[float], prev: list[float]) -> float:
        similarity = sum(a * b for a, b in zip(user, prev))
        z = self.bias + self.weights[-1] * similarity + sum(w * x for w, x in zip(self.weights, user))
        return 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, z))))


@dataclass(frozen=True)
class Scored:
    window: Window
    score: float


@dataclass(frozen=True)
class Scoring:
    scored: tuple[Scored, ...]
    head: Head | None
    latency_ms: int
    skipped_reason: str | None


def head_path(model: str) -> Path:
    return HEADS_DIR / f"{model.split('/')[-1]}.json"


@lru_cache(maxsize=4)
def load_head(model: str) -> Head | None:
    try:
        raw = json.loads(head_path(model).read_text())
    except (OSError, ValueError):
        return None
    return Head(
        model=str(raw["model"]),
        version=str(raw["version"]),
        weights=tuple(float(w) for w in raw["weights"]),
        bias=float(raw["bias"]),
        cutoffs={float(k): float(v) for k, v in raw["cutoffs"].items()},
    )


def windows(record: ConversationRecord, *, after: int) -> list[Window]:
    found: list[Window] = []
    assistant = ""
    user_index = -1
    for message in record.messages:
        if message.role == "assistant":
            assistant = (assistant + "\n" + message.content).strip()[-4 * PREV_CHARS :]
            continue
        if message.role != "user" or message.by_other_person or message.by_agent:
            continue
        user_index += 1
        if user_index > after and message.content.strip():
            found.append(Window(user_index, message.content[:USER_CHARS], assistant[-PREV_CHARS:]))
        assistant = ""
    return found


def score(found: list[Window], head: Head | None = None) -> Scoring:
    from src.ingest.embeddings import builtin_model_name, embed_builtin_texts

    head = head or load_head(builtin_model_name())
    if head is None:
        return Scoring((), None, 0, SKIPPED_NO_HEAD)
    if builtin_model_name() != head.model:
        return Scoring((), head, 0, SKIPPED_MODEL_MISMATCH)
    if not found:
        return Scoring((), head, 0, None)
    started = time.monotonic()
    vectors = embed_builtin_texts([w.user for w in found] + [w.prev or "-" for w in found])
    latency_ms = int((time.monotonic() - started) * 1000)
    if vectors is None:
        return Scoring((), head, latency_ms, SKIPPED_NO_EMBEDDINGS)
    count = len(found)
    scored = tuple(Scored(window, head.probability(vectors[i], vectors[count + i])) for i, window in enumerate(found))
    return Scoring(scored, head, latency_ms, None)
