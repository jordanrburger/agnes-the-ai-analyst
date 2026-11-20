from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from src.corporate_memory.usage import CHAT_SOURCE
from src.corporate_memory.use_report import DELIVERED, Evidence, candidate_basis, item_terms

logger = logging.getLogger(__name__)

JOB_KIND = "memory-use-judge"
WORKLOAD = "session_analysis"
PURPOSE = "memory_use_judge"
ROLE_LOADED = "loaded"
ROLE_CANDIDATE = "candidate"
ANSWER_CHARS = 16_000
STATEMENT_CHARS = 1_200
SUMMARY_CHARS = 2_000
MAX_ITEMS_PER_CALL = 12
MAX_OUTPUT_TOKENS = 1_000
FRAMING_TOKENS = 1_000
MAX_USD_LIMIT = 50.0

SYSTEM = (
    "You review one finished conversation between a person and a data analysis agent, and a list of the "
    "organisation's approved rules. For every rule listed, decide two things from the text given and nothing "
    "else. applies: the rule bears on the person's task, so a careful analyst would have followed it. used: the "
    "agent's final answer follows the rule or relies on it, whether or not it names the rule. A rule that does "
    "not apply is never used. Answer for every rule id listed, once."
)
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "judgements": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item_id": {"type": "string"},
                    "applies": {"type": "boolean"},
                    "used": {"type": "boolean"},
                },
                "required": ["item_id", "applies", "used"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["judgements"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Task:
    thread_id: str
    summary: str
    answer: str
    items: tuple[Mapping, ...]
    roles: Mapping[str, str]

    def prompt(self) -> str:
        rules = "\n\n".join(
            f"Rule {item['id']}: {item.get('title') or ''}\n{str(item.get('statement') or '')[:STATEMENT_CHARS]}"
            for item in self.items
        )
        return (
            f"Task summary:\n{self.summary[:SUMMARY_CHARS]}\n\n"
            f"Final answer:\n{self.answer[:ANSWER_CHARS]}\n\n"
            f"Rules:\n{rules}"
        )


def judge_roles(evidence: Evidence) -> dict[str, dict[str, str]]:
    roles: dict[str, dict[str, str]] = {}
    chats = [c for c in evidence.conversations if c.source == CHAT_SOURCE]
    for item in evidence.items:
        item_id = str(item["id"])
        cited = {c.key for c in chats if item_id in evidence.cited.get(c.key, ())}
        cited_topics = {c.topic for c in chats if c.key in cited and c.topic}
        terms = item_terms(item)
        for c in chats:
            if c.key in cited:
                continue
            if DELIVERED in evidence.kinds.get(c.key, {}).get(item_id, ()):
                roles.setdefault(c.thread_id, {})[item_id] = ROLE_LOADED
            elif evidence.eligible(item, c) and any(candidate_basis(c, cited_topics, terms)):
                roles.setdefault(c.thread_id, {})[item_id] = ROLE_CANDIDATE
    return roles


def plan(evidence: Evidence, answers: Mapping[str, str]) -> list[Task]:
    from app.chat.sources import strip_block

    by_id = {str(item["id"]): item for item in evidence.items}
    summaries = {c.thread_id: c.summary for c in evidence.conversations if c.source == CHAT_SOURCE}
    tasks: list[Task] = []
    for thread_id, roles in sorted(judge_roles(evidence).items()):
        answer = strip_block(answers.get(thread_id) or "").strip()
        if not answer:
            continue
        ids = sorted(roles)
        for start in range(0, len(ids), MAX_ITEMS_PER_CALL):
            chunk = ids[start : start + MAX_ITEMS_PER_CALL]
            tasks.append(
                Task(
                    thread_id=thread_id,
                    summary=summaries.get(thread_id, ""),
                    answer=answer,
                    items=tuple(by_id[i] for i in chunk),
                    roles={i: roles[i] for i in chunk},
                )
            )
    return tasks


class BudgetSpent(Exception):
    pass


class SecondModelRefused(Exception):
    pass


def attempt_ceiling_usd(model: str | None, task: Task) -> float:
    from src.llm_pricing import call_cost_usd

    sent = f"{SYSTEM}{task.prompt()}{json.dumps(SCHEMA)}".encode()
    return call_cost_usd(
        model=model or None,
        input_tokens=len(sent) + FRAMING_TOKENS,
        output_tokens=MAX_OUTPUT_TOKENS,
        external_rates=True,
    )


def usage_cost_usd(by_model: Mapping[str, Mapping[str, int]]) -> float | None:
    from src.llm_pricing import call_cost_usd

    measured = sum(int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0) for u in by_model.values())
    if measured <= 0:
        return None
    return sum(
        call_cost_usd(
            model=model or None,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cache_read_tokens=int(usage.get("cache_read_input_tokens") or 0),
            cache_creation_tokens=int(usage.get("cache_creation_input_tokens") or 0),
            external_rates=True,
        )
        for model, usage in by_model.items()
    )


class Budget:
    def __init__(self, max_usd: float) -> None:
        self.max_usd = max_usd
        self.spent = 0.0
        self.estimated_calls = 0

    def reserve(self, usd: float) -> None:
        if self.spent + usd > self.max_usd:
            raise BudgetSpent
        self.spent += usd

    def settle(self, reserved: float, actual: float | None) -> None:
        if actual is None:
            self.estimated_calls += 1
            return
        self.spent += actual - reserved


class Reservation:
    def __init__(self, budget: Budget, model: str, task: Task) -> None:
        self.budget = budget
        self.model = model
        self.task = task
        self.attempts = 0
        self.reserved = 0.0

    def __call__(self) -> None:
        if self.attempts:
            raise SecondModelRefused
        ceiling = attempt_ceiling_usd(self.model, self.task)
        self.budget.reserve(ceiling)
        self.reserved = ceiling
        self.attempts = 1


def _empty_item(item: Mapping) -> dict[str, Any]:
    return {
        "item_id": str(item["id"]),
        "title": str(item.get("title") or ""),
        "judged_loaded": 0,
        "applied_when_loaded": 0,
        "used_when_loaded": 0,
        "judged_candidates": 0,
        "confirmed_misses": 0,
        "unanswered": 0,
    }


def judge(
    tasks: Sequence[Task],
    items: Sequence[Mapping],
    *,
    model: str,
    max_usd: float,
    call: Callable[[Task, Reservation], Mapping[str, Any]],
    actual_cost: Callable[[], float | None],
) -> dict[str, Any]:
    counts = {str(item["id"]): _empty_item(item) for item in items}
    budget = Budget(max_usd)
    made = failed = 0
    stopped = None
    for task in tasks:
        reservation = Reservation(budget, model, task)
        payload: Mapping[str, Any] | None = None
        try:
            payload = call(task, reservation)
        except BudgetSpent:
            stopped = "max_usd"
        except Exception:
            logger.warning("memory use judge: the call for one conversation failed", exc_info=True)
        if reservation.attempts:
            made += 1
            budget.settle(reservation.reserved, actual_cost())
        if stopped:
            break
        if payload is None:
            failed += 1
            for item_id in task.roles:
                counts[item_id]["unanswered"] += 1
            continue
        answered = {str(j.get("item_id")): j for j in payload.get("judgements") or [] if isinstance(j, Mapping)}
        for item_id, role in task.roles.items():
            row = counts[item_id]
            verdict = answered.get(item_id)
            if verdict is None:
                row["unanswered"] += 1
                continue
            applies = bool(verdict.get("applies"))
            used = applies and bool(verdict.get("used"))
            if role == ROLE_LOADED:
                row["judged_loaded"] += 1
                row["applied_when_loaded"] += applies
                row["used_when_loaded"] += used
            else:
                row["judged_candidates"] += 1
                row["confirmed_misses"] += applies
    per_item = sorted(counts.values(), key=lambda r: (-r["judged_loaded"], -r["judged_candidates"], r["item_id"]))
    return {
        "model": model,
        "calls_planned": len(tasks),
        "calls_made": made,
        "calls_failed": failed,
        "max_usd": max_usd,
        "spent_usd": round(budget.spent, 6),
        "calls_priced_by_estimate": budget.estimated_calls,
        "stopped": stopped,
        "items": per_item,
    }


def _extractor() -> Any:
    from app.worker.kinds_session_facets import session_analysis_extractor

    return session_analysis_extractor(configured_model() or None, PURPOSE)


def configured_model() -> str:
    from app.instance_config import get_value

    value = get_value("session_analysis", "model", default="")
    return value.strip() if isinstance(value, str) else ""


def _model(extractor: Any) -> str:
    from src.session_analysis.llm_model import extractor_model

    return extractor_model(extractor)


def _resolved_model() -> str:
    try:
        return _model(_extractor())
    except Exception:
        logger.warning("memory use judge: the session analysis model could not be resolved", exc_info=True)
        return ""


def _answers(evidence: Evidence) -> dict[str, str]:
    from app.auth.session_sensitivity import chat_analysis_readiness
    from src.repositories import session_facets_repo

    threads = sorted({t for t in judge_roles(evidence)})
    readiness = chat_analysis_readiness(threads)
    ready = [t for t in threads if readiness.get(t) == "ready"]
    return session_facets_repo().final_answers(ready, chars=ANSWER_CHARS)


def estimate(days: int, now: datetime, max_usd: float, *, extractor: Any = None) -> dict[str, Any]:
    from src.corporate_memory.use_report import gather

    evidence = gather(days, now, transcripts=True)
    tasks = plan(evidence, _answers(evidence))
    model = _model(extractor) if extractor is not None else _resolved_model()
    total = sum(attempt_ceiling_usd(model, task) for task in tasks)
    return {
        "days": days,
        "model": model,
        "conversations": len({t.thread_id for t in tasks}),
        "calls": len(tasks),
        "pairs": sum(len(t.roles) for t in tasks),
        "estimated_usd_ceiling": round(total, 6),
        "max_usd": max_usd,
        "fits_cap": total <= max_usd,
    }


def run(days: int, now: datetime, max_usd: float, *, extractor: Any = None) -> dict[str, Any]:
    from src.corporate_memory.use_report import gather
    from src.observability.llm_context import llm_context

    if not 0 < max_usd <= MAX_USD_LIMIT:
        raise ValueError(f"max_usd must be above 0 and at most {MAX_USD_LIMIT}")
    evidence = gather(days, now, transcripts=True)
    tasks = plan(evidence, _answers(evidence))
    built = extractor if extractor is not None else _extractor()
    model = _model(built)

    def call(task: Task, reservation: Reservation) -> Mapping[str, Any]:
        with llm_context(workload=WORKLOAD, purpose=PURPOSE, subject_id=task.thread_id):
            return built.extract_json(
                prompt=task.prompt(),
                max_tokens=MAX_OUTPUT_TOKENS,
                json_schema=SCHEMA,
                schema_name=PURPOSE,
                system=SYSTEM,
                max_attempts=1,
                before_attempt=reservation,
            )

    def actual_cost() -> float | None:
        from connectors.llm.cascade import usage_by_model

        return usage_cost_usd(usage_by_model(built))

    result = judge(tasks, evidence.items, model=model, max_usd=max_usd, call=call, actual_cost=actual_cost)
    return {"days": days, "generated_at": now.isoformat(), **result}
