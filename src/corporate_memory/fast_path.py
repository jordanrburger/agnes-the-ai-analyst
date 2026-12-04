from __future__ import annotations

import contextvars
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from src.session_analysis.record import ConversationRecord

HEADS_DIR = Path(__file__).with_name("fast_path_heads")
USER_CHARS = 2500
PREV_CHARS = 1200
SKIPPED_NO_HEAD = "no_head"
SKIPPED_MODEL_MISMATCH = "model_mismatch"
SKIPPED_NO_EMBEDDINGS = "no_embeddings"
EMBEDDING = "embedding"
DECISION_MODEL = "decision_model"
DECISION_MODEL_PARALLEL = 4
DECISION_MODEL_MAX_MESSAGES = 16
SKIPPED_BACKLOG = "decision_model_backlog"
FIRST_MESSAGE = "(none: this is the first message)"
_SYSTEM_BLOCKS = re.compile(
    r"<(system-reminder|local-command-caveat|local-command-stdout|local-command-stderr|bash-input|bash-stdout|"
    r"bash-stderr|command-name|command-message|command-args|user-prompt-submit-hook|ide_selection|ide_opened_file)>"
    r".*?</\1>",
    re.S | re.I,
)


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
    scorer: str = EMBEDDING
    questions: dict[str, str] = field(default_factory=dict)
    question: str = ""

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
    reasons: dict[int, str] = field(default_factory=dict)

    def reason(self, turn_index: int) -> str | None:
        return self.reasons.get(turn_index, self.skipped_reason)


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
        weights=tuple(float(w) for w in raw.get("weights", ())),
        bias=float(raw.get("bias", 0.0)),
        cutoffs={float(k): float(v) for k, v in raw["cutoffs"].items()},
        scorer=str(raw.get("scorer", EMBEDDING)),
        questions={str(k): str(v) for k, v in (raw.get("questions") or {}).items()},
        question=str(raw.get("question", "")),
    )


def scorer() -> str:
    from app.switches import switch_value

    return DECISION_MODEL if switch_value("brain_fast_path_scorer") == DECISION_MODEL else EMBEDDING


def active_head() -> Head | None:
    if scorer() == DECISION_MODEL:
        from src.decision_model import configured_model

        model = configured_model()
        head = load_head(model) if model else None
        return head if head is not None and head.scorer == DECISION_MODEL else None
    from src.ingest.embeddings import builtin_model_name

    return load_head(builtin_model_name())


def decision_state(window: Window) -> dict[str, str]:
    prev = window.prev[-PREV_CHARS:].strip()
    return {
        "previous_assistant_answer": prev or FIRST_MESSAGE,
        "person_message": _SYSTEM_BLOCKS.sub(" ", window.user[:USER_CHARS]).strip(),
    }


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


def _decision_scores(found: list[Window], head: Head) -> Scoring:
    from src.decision_model import DecisionModelError, ask
    from src.observability.llm_context import llm_context

    def one(window: Window) -> float | str:
        with llm_context(workload="corporate_memory", purpose="fast_path"):
            try:
                return ask(decision_state(window), head.questions).probabilities[head.question]
            except DecisionModelError as exc:
                return f"{DECISION_MODEL}_{exc.code}"

    recent = found[-DECISION_MODEL_MAX_MESSAGES:]
    reasons = {w.turn_index: SKIPPED_BACKLOG for w in found[: len(found) - len(recent)]}
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=min(len(recent), DECISION_MODEL_PARALLEL)) as pool:
        futures = [pool.submit(contextvars.copy_context().run, one, window) for window in recent]
        results = [future.result() for future in futures]
    latency_ms = int((time.monotonic() - started) * 1000)
    scored = tuple(Scored(w, r) for w, r in zip(recent, results) if isinstance(r, float))
    reasons.update({w.turn_index: r for w, r in zip(recent, results) if isinstance(r, str)})
    failed = [r for r in results if isinstance(r, str)]
    return Scoring(scored, head, latency_ms, failed[0] if failed else None, reasons)


def score(found: list[Window], head: Head | None = None) -> Scoring:
    if head is None and scorer() == DECISION_MODEL:
        from src.decision_model import NOT_CONFIGURED, configured_model

        head = active_head()
        if head is None:
            return Scoring((), None, 0, SKIPPED_NO_HEAD if configured_model() else f"{DECISION_MODEL}_{NOT_CONFIGURED}")
        if not found:
            return Scoring((), head, 0, None)
        return _decision_scores(found, head)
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
