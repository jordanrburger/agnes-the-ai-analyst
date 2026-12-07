from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from decimal import ROUND_CEILING, Decimal

from app import instance_config
from src.agent_scope_intersection import agent_is_passthrough
from src.brain_score import access
from src.brain_score.grading.judge import JUDGE_VERSION
from src.brain_score.types import GRADER_VERSION, Weights
from src.repositories import agents_repo, brain_score_repo, users_repo

JOB_KIND = "brain-score-run"
DEFAULT_ATTEMPT_USD = Decimal("0.43")
MAX_ANSWERS_PER_RUN = 500
COST_HISTORY = 200
_CENT = Decimal("0.01")
_PER_ANSWER_STEP = Decimal("0.0001")


@dataclass(frozen=True)
class Plan:
    pairs: list[tuple[str, str]]
    slots: list[tuple[str, str, int]]
    expectation_versions: dict[str, int]
    outcomes: dict[str, str]
    weights: Weights
    per_attempt_usd: Decimal
    estimate_usd: Decimal
    blocked_personas: list[dict] = field(default_factory=list)
    per_answer_usd: Decimal = DEFAULT_ATTEMPT_USD
    questions: dict[str, dict] = field(default_factory=dict)
    story: dict | None = None
    story_blocked: list[dict] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "pairs": [list(p) for p in self.pairs],
            "slots": [list(s) for s in self.slots],
            "expectation_versions": dict(self.expectation_versions),
            "outcomes": dict(self.outcomes),
            "weights": asdict(self.weights),
            "per_attempt_usd": str(self.per_attempt_usd),
            "estimate_usd": str(self.estimate_usd),
            "blocked_personas": [dict(b) for b in self.blocked_personas],
            "per_answer_usd": str(self.per_answer_usd),
            "questions": {k: dict(v) for k, v in self.questions.items()},
            "story": self.story,
            "story_blocked": [dict(b) for b in self.story_blocked],
        }

    @classmethod
    def from_json(cls, data: dict) -> Plan:
        return cls(
            pairs=[(str(q), str(p)) for q, p in data.get("pairs") or []],
            slots=[(str(q), str(p), int(r)) for q, p, r in data.get("slots") or []],
            expectation_versions={str(k): int(v) for k, v in (data.get("expectation_versions") or {}).items()},
            outcomes={str(k): str(v) for k, v in (data.get("outcomes") or {}).items()},
            weights=Weights.from_mapping(data.get("weights")),
            per_attempt_usd=Decimal(str(data.get("per_attempt_usd") or "0")),
            estimate_usd=Decimal(str(data.get("estimate_usd") or "0")),
            blocked_personas=[dict(b) for b in data.get("blocked_personas") or []],
            per_answer_usd=Decimal(str(data.get("per_answer_usd") or DEFAULT_ATTEMPT_USD)),
            questions={str(k): dict(v) for k, v in (data.get("questions") or {}).items()},
            story=data.get("story"),
            story_blocked=[dict(b) for b in data.get("story_blocked") or []],
        )


@dataclass(frozen=True)
class Selection:
    pairs: list[tuple[str, str]]
    slots: list[tuple[str, str, int]]
    expectation_versions: dict[str, int]
    outcomes: dict[str, str]
    blocked_personas: list[dict]
    questions: dict[str, dict] = field(default_factory=dict)


def pair_key(question_id: str, persona_id: str) -> str:
    return f"{question_id}:{persona_id}"


def _display_name(user: dict | None, fallback: str) -> str:
    if not user:
        return fallback
    return str(user.get("name") or user.get("email") or fallback)


def persona_agent_blocked(persona_user_id: str, *, label: str | None = None) -> str | None:
    agent = next((a for a in agents_repo().list_for_user(persona_user_id) if a.get("is_default")), None)
    if agent is None or agent_is_passthrough(agent):
        return None
    name = label or _display_name(users_repo().get_by_id(persona_user_id), "This person")
    return (
        f"{name}'s default assistant is limited to some tables, tools or memory, so a run cannot answer as {name} yet."
    )


@dataclass(frozen=True)
class SetRows:
    personas: list[dict]
    questions: list[dict]
    expectations: list[dict]

    @classmethod
    def load(cls, set_id: str) -> SetRows:
        repo = brain_score_repo()
        return cls(repo.list_personas(set_id), repo.list_questions(set_id), repo.list_expectations(set_id))


def _blocked(persona: dict, caller_user_id: str, may_use: bool | None = None) -> dict | None:
    label = persona["label"] or persona["user_id"]
    user = users_repo().get_by_id(persona["user_id"])
    if user is None or not bool(user.get("active", True)) or user.get("deactivated_at") is not None:
        code, reason = "persona_inactive", f"{label}'s account is deactivated."
    elif not (access.may_use_persona(caller_user_id, persona["user_id"]) if may_use is None else may_use):
        code, reason = "may_not_view", f"You may not view as {label}."
    else:
        narrowed = persona_agent_blocked(persona["user_id"], label=label)
        if narrowed is None:
            return None
        code, reason = "agent_narrowed", narrowed
    return {"persona_id": persona["id"], "label": label, "code": code, "reason": reason}


def per_answer_usd(set_id: str) -> Decimal:
    median = brain_score_repo().median_attempt_cost_usd(set_id, limit=COST_HISTORY)
    if median is None:
        return DEFAULT_ATTEMPT_USD
    return median.quantize(_PER_ANSWER_STEP, rounding=ROUND_CEILING)


def estimate_plan(set_id: str, slot_count: int) -> tuple[Decimal, Decimal]:
    per_answer = per_answer_usd(set_id)
    return per_answer, (per_answer * slot_count).quantize(_CENT, rounding=ROUND_CEILING)


def reservation_usd(set_id: str, per_answer: Decimal) -> Decimal:
    highest = brain_score_repo().highest_attempt_cost_usd(set_id, limit=COST_HISTORY)
    return per_answer if highest is None else max(per_answer, highest)


def select_pairs(
    set_id: str,
    *,
    caller_user_id: str,
    persona_ids: list[str] | None,
    rows: SetRows | None = None,
    may_use: dict[str, bool] | None = None,
) -> Selection:
    rows = rows or SetRows.load(set_id)
    personas = rows.personas
    if persona_ids is not None:
        chosen = set(persona_ids)
        personas = [p for p in personas if p["id"] in chosen]
    known = may_use or {}
    blocked = [b for b in (_blocked(p, caller_user_id, known.get(p["id"])) for p in personas) if b is not None]
    blocked_ids = {b["persona_id"] for b in blocked}
    usable = {p["id"] for p in personas if p["id"] not in blocked_ids}
    listed = {q["id"]: q for q in rows.questions}
    repeats = {question_id: int(q["repeats"]) for question_id, q in listed.items()}
    pairs: list[tuple[str, str]] = []
    slots: list[tuple[str, str, int]] = []
    versions: dict[str, int] = {}
    outcomes: dict[str, str] = {}
    for expectation in rows.expectations:
        question_id, persona_id = expectation["question_id"], expectation["persona_id"]
        if question_id not in repeats or persona_id not in usable:
            continue
        key = pair_key(question_id, persona_id)
        pairs.append((question_id, persona_id))
        slots.extend((question_id, persona_id, r) for r in range(repeats[question_id]))
        versions[key] = int(expectation["version"])
        outcomes[key] = str((expectation["checks"] or {}).get("outcome") or "answer")
    asked = {
        question_id: {"question": listed[question_id]["question"], "trusted_path": listed[question_id]["trusted_path"]}
        for question_id, _ in pairs
    }
    return Selection(pairs, slots, versions, outcomes, blocked, asked)


def _story_blocked(story: dict | None, caller_user_id: str) -> list[dict]:
    if not story:
        return []
    repo = brain_score_repo()
    speakers = {step["persona_id"] for step in story["steps"] if step["kind"] == "chat"}
    blocked = []
    for persona_id in sorted(speakers):
        persona = repo.get_persona(persona_id)
        if persona is None or persona.get("archived_at") is not None:
            blocked.append(
                {"persona_id": persona_id, "code": "persona_removed", "reason": "A story speaker left the set."}
            )
        elif (found := _blocked(persona, caller_user_id)) is not None:
            blocked.append(found)
    return blocked


def build_plan(
    set_id: str, *, caller_user_id: str, persona_ids: list[str] | None, story_mode: str | None = None
) -> Plan:
    from src.brain_score.story_phase import story_estimate_usd, story_snapshot

    chosen = select_pairs(set_id, caller_user_id=caller_user_id, persona_ids=persona_ids)
    per_answer, estimate = estimate_plan(set_id, len(chosen.slots))
    story = story_snapshot(set_id, mode=story_mode)
    estimate = (estimate + story_estimate_usd(story)).quantize(_CENT, rounding=ROUND_CEILING)
    return Plan(
        pairs=chosen.pairs,
        slots=chosen.slots,
        expectation_versions=chosen.expectation_versions,
        outcomes=chosen.outcomes,
        weights=Weights.from_mapping(instance_config.get_brain_score_settings().weights),
        per_attempt_usd=reservation_usd(set_id, per_answer),
        estimate_usd=estimate,
        blocked_personas=chosen.blocked_personas,
        per_answer_usd=per_answer,
        questions=chosen.questions,
        story=story,
        story_blocked=_story_blocked(story, caller_user_id),
    )


def plan_hash(plan: Plan) -> str:
    hashed: dict = {
        "slots": sorted(list(s) for s in plan.slots),
        "questions": {k: [v.get("question"), v.get("trusted_path")] for k, v in plan.questions.items()},
        "weights": asdict(plan.weights),
        "grader_version": GRADER_VERSION,
        "judge_version": JUDGE_VERSION,
    }
    if plan.story:
        hashed["story"] = plan.story["digest"]
    canonical = json.dumps(
        hashed,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()
