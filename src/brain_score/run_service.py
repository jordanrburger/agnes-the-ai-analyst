from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import uuid4

from app import instance_config
from app.version import APP_VERSION
from app.worker.registry import job_max_attempts
from src.audit_helpers import log_safe
from src.brain_score import access
from src.brain_score import plan as planning
from src.brain_score.checks import summarize
from src.brain_score.grading.numbers import Amount, find_amounts
from src.brain_score.score import aggregate_repeats, attempt_points, compute_breakdown
from src.brain_score.story_phase import story_chats, story_estimate_usd
from src.brain_score.story_phase import summary as story_summary
from src.brain_score.service import BrainScoreRefusal, run_row, run_rows
from src.brain_score.types import Breakdown, Checks, PairResult
from src.repositories import brain_score_repo, chat_message_repo, jobs_repo
from src.repositories.brain_score_pg import ActiveRunExists, StaleExpectation

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("queued", "running")
RUNS_LIMIT_MAX = 100
TRANSCRIPT_MAX = 200
CONTENT_FIELDS = (
    "expected_text",
    "answer",
    "leaked",
    "transcript",
    "drift",
    "diagnosis",
    "tools",
    "from_answer",
    "to_answer",
)
_BODY = re.compile(r"\d(?:[\d.,'\s]*\d)?")
_TOOL_DONE = ("output-available", "output-error")


def _set_or_404(set_id: str) -> dict:
    found = brain_score_repo().get_set(set_id)
    if found is None:
        raise BrainScoreRefusal(404, "set_not_found", "There is no Brain Score set with this id.")
    return found


def run_or_404(run_id: str) -> dict:
    found = brain_score_repo().get_run(run_id)
    if found is None:
        raise BrainScoreRefusal(404, "run_not_found", "There is no Brain Score run with this id.")
    return found


def _usd(value: Decimal) -> float:
    return float(value)


def _checked_personas(set_id: str, persona_ids: list[str] | None) -> list[str] | None:
    if persona_ids is None:
        return None
    known = {p["id"] for p in brain_score_repo().list_personas(set_id)}
    chosen = list(dict.fromkeys(persona_ids))
    if not chosen or any(pid not in known for pid in chosen):
        raise BrainScoreRefusal(
            422, "unknown_persona", "Choose people who are personas of this set.", field="persona_ids"
        )
    return chosen


def _enqueue(run_id: str) -> dict:
    job = jobs_repo().enqueue(
        planning.JOB_KIND,
        {"run_id": run_id},
        max_attempts=job_max_attempts(planning.JOB_KIND),
        idempotency_key=f"{planning.JOB_KIND}:{run_id}",
    )
    if job is None:
        raise BrainScoreRefusal(503, "enqueue_failed", "The run was saved but not queued. Try again.")
    return job


def _audit(user: dict, set_id: str, **params: object) -> None:
    log_safe(
        user_id=user["id"],
        action="brain_score.run.start",
        resource=f"brain_score_set:{set_id}",
        params={"set_id": set_id, **params},
        result="success",
    )


def _nothing_to_run(plan: planning.Plan) -> BrainScoreRefusal:
    reasons = " ".join(b["reason"] for b in plan.blocked_personas)
    message = "There is nothing to ask: add a question with an expected answer for a person you may view as."
    return BrainScoreRefusal(422, "nothing_to_run", f"{message} {reasons}" if reasons else message)


def _queued(run: dict, *, user: dict, created: bool) -> tuple[int, dict]:
    repo = brain_score_repo()
    slots = planning.Plan.from_json(run["plan"]).slots
    repo.create_slots(run["id"], slots)
    if run.get("coverage") is None:
        repo.transition_run(run["id"], ("queued",), "queued", coverage={"done": 0, "planned": len(slots)})
    job = _enqueue(run["id"])
    if run.get("job_id") is None:
        repo.transition_run(run["id"], ("queued",), "queued", job_id=str(job["id"]))
    _audit(
        user,
        run["set_id"],
        confirmed=True,
        run_id=run["id"],
        answers=len(slots),
        estimate_usd=str(run["estimate_usd"]),
        deduped=not created,
    )
    return 202, {"run_id": run["id"], "job_id": str(job["id"]), "deduped": not created}


def start_run(
    set_id: str,
    *,
    user: dict,
    token_kind: str,
    confirm: bool,
    budget_usd: Decimal | None,
    idempotency_key: str | None,
    persona_ids: list[str] | None,
    story_mode: str | None = None,
) -> tuple[int, dict]:
    found = _set_or_404(set_id)
    repo = brain_score_repo()
    if confirm and idempotency_key:
        earlier = repo.run_by_idempotency_key(set_id, idempotency_key)
        if earlier is not None:
            return _queued(earlier, user=user, created=False)
    if found["archived_at"] is not None:
        raise BrainScoreRefusal(409, "set_archived", "This set is archived. Unarchive it to run it.")
    chosen = _checked_personas(set_id, persona_ids)
    plan = planning.build_plan(set_id, caller_user_id=user["id"], persona_ids=chosen, story_mode=story_mode)
    if not plan.slots:
        raise _nothing_to_run(plan)
    if len(plan.slots) > planning.MAX_ANSWERS_PER_RUN:
        raise BrainScoreRefusal(
            422,
            "plan_too_large",
            f"A run asks at most {planning.MAX_ANSWERS_PER_RUN} answers; this one would ask {len(plan.slots)}. "
            "Choose fewer people or questions.",
        )
    if story_mode is not None and plan.story is None:
        raise BrainScoreRefusal(409, "no_story", "This set has no story to record or play live.")
    if plan.story_blocked:
        reasons = " ".join(str(b["reason"]) for b in plan.story_blocked)
        raise BrainScoreRefusal(
            409, "story_persona_blocked", f"The set's story speaks as someone this run cannot use. {reasons}"
        )
    budget = (
        budget_usd
        if budget_usd is not None
        else Decimal(str(instance_config.get_brain_score_settings().default_budget_usd))
    )
    if not confirm:
        _audit(
            user,
            set_id,
            confirmed=False,
            run_id=None,
            answers=len(plan.slots),
            estimate_usd=str(plan.estimate_usd),
            deduped=False,
        )
        return 200, {
            "answers": len(plan.slots),
            "questions": len({q for q, _ in plan.pairs}),
            "people": len({p for _, p in plan.pairs}),
            "estimate_usd": _usd(plan.estimate_usd),
            "per_answer_usd": _usd(plan.per_answer_usd),
            "budget_usd": _usd(budget),
            "blocked_personas": plan.blocked_personas,
            **(
                {
                    "story": {
                        "chats": story_chats(plan.story),
                        "estimate_usd": _usd(story_estimate_usd(plan.story)),
                        "mode": plan.story["mode"],
                    }
                }
                if plan.story
                else {}
            ),
        }
    try:
        run, created = repo.create_run(
            set_id,
            user["id"],
            token_kind,
            plan.to_json(),
            planning.plan_hash(plan),
            plan.estimate_usd,
            budget,
            idempotency_key or uuid4().hex,
            APP_VERSION,
        )
    except ActiveRunExists as exc:
        raise BrainScoreRefusal(
            409,
            "run_in_progress",
            "A run of this set is already going. Wait for it to end or cancel it.",
            run_id=exc.run_id,
        ) from None
    return _queued(run, user=user, created=created)


def cancel_run(run_id: str, *, user: dict) -> dict:
    run_or_404(run_id)
    cancelled = brain_score_repo().transition_run(
        run_id, ACTIVE_STATUSES, "cancelled", stop_reason="cancelled", finished_at=datetime.now(UTC)
    )
    current = run_or_404(run_id)
    return {"run_id": run_id, "status": current["status"], "cancelled": cancelled}


def list_runs(set_id: str, *, limit: int, cursor: str | None) -> dict:
    _set_or_404(set_id)
    size = max(1, min(limit, RUNS_LIMIT_MAX))
    rows = brain_score_repo().list_runs(set_id, limit=size + 1, cursor=cursor)
    page = rows[:size]
    has_more = len(rows) > size
    return {
        "data": run_rows(page) if page else [],
        "has_more": has_more,
        "next_cursor": page[-1]["id"] if has_more else None,
    }


def _pairs_of(pairs: list[list[str]] | list[tuple[str, str]]) -> list[list[str]]:
    return [[str(q), str(p)] for q, p in pairs]


def breakdown_to_json(b: Breakdown) -> dict:
    return {
        "score": b.score,
        "complete": b.complete,
        "coverage": list(b.coverage),
        "right": list(b.right),
        "trusted": list(b.trusted),
        "access": list(b.access),
        "leaks": b.leaks,
        "median_steps": b.median_steps,
        "cost_usd": str(b.cost_usd),
        "cost_per_answer_usd": None if b.cost_per_answer_usd is None else str(b.cost_per_answer_usd),
        "comparable_to": b.comparable_to,
        "change": b.change,
        "regressions": _pairs_of(b.regressions),
        "fixes": _pairs_of(b.fixes),
    }


def _pair_tuple(value: Any) -> tuple[int, int]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return int(value[0] or 0), int(value[1] or 0)
    return 0, 0


def breakdown_from_json(d: dict) -> Breakdown:
    per_answer = d.get("cost_per_answer_usd")
    return Breakdown(
        score=d.get("score"),
        complete=bool(d.get("complete")),
        coverage=_pair_tuple(d.get("coverage")),
        right=_pair_tuple(d.get("right")),
        trusted=_pair_tuple(d.get("trusted")),
        access=_pair_tuple(d.get("access")),
        leaks=int(d.get("leaks") or 0),
        median_steps=d.get("median_steps"),
        cost_usd=Decimal(str(d.get("cost_usd") or "0")),
        cost_per_answer_usd=None if per_answer is None else Decimal(str(per_answer)),
        comparable_to=d.get("comparable_to"),
        change=d.get("change"),
        regressions=[(str(q), str(p)) for q, p in d.get("regressions") or []],
        fixes=[(str(q), str(p)) for q, p in d.get("fixes") or []],
    )


def breakdown_out(stored: dict | None) -> dict | None:
    if not isinstance(stored, dict):
        return None
    b = breakdown_from_json(stored)
    comparable = b.comparable_to is not None and b.change is not None
    return {
        "score": b.score,
        "complete": b.complete,
        "coverage": list(b.coverage),
        "right": list(b.right),
        "trusted": list(b.trusted),
        "access": list(b.access),
        "leaks": b.leaks,
        "median_steps": b.median_steps,
        "cost_usd": float(b.cost_usd),
        "cost_per_answer_usd": None if b.cost_per_answer_usd is None else float(b.cost_per_answer_usd),
        "comparable_to": b.comparable_to if comparable else None,
        "change": b.change if comparable else None,
        "regressions": _pairs_of(b.regressions) if comparable else [],
        "fixes": _pairs_of(b.fixes) if comparable else [],
    }


def plan_of(run: dict) -> planning.Plan:
    return planning.Plan.from_json(run["plan"])


def _with_outcome(attempts: list[dict], plan: planning.Plan) -> list[dict]:
    return [
        {**a, "outcome": plan.outcomes.get(planning.pair_key(a["question_id"], a["persona_id"]), "answer")}
        for a in attempts
        if a.get("answer_grade") is not None
    ]


def _run_pairs(run: dict) -> list[PairResult]:
    return aggregate_repeats(_with_outcome(brain_score_repo().list_attempts(run["id"]), plan_of(run)))


def _previous_finished(run: dict) -> dict | None:
    repo = brain_score_repo()
    cursor: str | None = run["id"]
    while cursor is not None:
        page = repo.list_runs(run["set_id"], limit=RUNS_LIMIT_MAX, cursor=cursor)
        found = next((r for r in page if r["status"] == "finished"), None)
        if found is not None:
            return found
        cursor = page[-1]["id"] if len(page) == RUNS_LIMIT_MAX else None
    return None


def scored_breakdown(run: dict) -> Breakdown:
    plan = plan_of(run)
    previous = _previous_finished(run)
    stored = previous.get("breakdown") if previous else None
    breakdown = compute_breakdown(
        _run_pairs(run),
        plan.weights,
        planned_pairs=len(plan.pairs),
        previous=breakdown_from_json(stored) if isinstance(stored, dict) else None,
        previous_plan_hash=previous["plan_hash"] if previous else None,
        plan_hash=run["plan_hash"],
        previous_pairs=_run_pairs(previous) if previous else (),
    )
    if breakdown.comparable_to is not None and breakdown.change is None:
        breakdown = replace(breakdown, comparable_to=None, regressions=[], fixes=[])
    return breakdown


def _rescored(run_id: str) -> Breakdown:
    run = run_or_404(run_id)
    breakdown = scored_breakdown(run)
    fields: dict[str, Any] = {"breakdown": breakdown_to_json(breakdown)}
    if run["status"] == "finished":
        fields["score"] = breakdown.score
    brain_score_repo().transition_run(run_id, (run["status"],), run["status"], **fields)
    return breakdown


def rescore(run_id: str) -> Breakdown:
    with brain_score_repo().run_lock(run_id):
        return _rescored(run_id)


def _cell_status(statuses: list[str]) -> str:
    if not statuses:
        return "waiting"
    for status, shown in (("running", "running"), ("pending", "waiting"), ("error", "error"), ("skipped", "skipped")):
        if status in statuses:
            return shown
    return "done"


def _change(current: PairResult | None, before: PairResult | None) -> str | None:
    if current is None or before is None or current.points is None or before.points is None:
        return None
    if current.points < before.points:
        return "worse"
    if current.points > before.points:
        return "better"
    return None


def run_detail(run_id: str) -> dict:
    run = run_or_404(run_id)
    plan = plan_of(run)
    attempts = brain_score_repo().list_attempts(run_id)
    graded = {(p.question_id, p.persona_id): p for p in aggregate_repeats(_with_outcome(attempts, plan))}
    previous = _previous_finished(run)
    before = (
        {(p.question_id, p.persona_id): p for p in _run_pairs(previous)}
        if previous is not None and previous["plan_hash"] == run["plan_hash"]
        else {}
    )
    slots: dict[tuple[str, str], list[dict]] = {}
    for attempt in attempts:
        slots.setdefault((attempt["question_id"], attempt["persona_id"]), []).append(attempt)
    grid = []
    for key in plan.pairs:
        repeats = sorted(slots.get(key, []), key=lambda a: a["repeat_index"])
        pair = graded.get(key)
        grid.append(
            {
                "question_id": key[0],
                "persona_id": key[1],
                "attempt_id": _evidence(repeats, pair.answer_grade if pair else None)["id"] if repeats else None,
                "grade": pair.answer_grade if pair else None,
                "path": pair.path_grade if pair else None,
                "leak": bool(pair.leak) if pair else False,
                "change": _change(pair, before.get(key)),
                "status": _cell_status([a["status"] for a in repeats]),
            }
        )
    return {
        "run": run_row(run),
        "breakdown": breakdown_out(run.get("breakdown")),
        "grid": grid,
        "questions": _run_questions(run, plan, attempts),
        "personas": _run_personas(run, plan, attempts),
        **({"story": story_summary(run_id, plan.story.get("mode"))} if plan.story else {}),
    }


def _referenced(plan: planning.Plan, attempts: list[dict], at: int, field: str) -> list[str]:
    return list(dict.fromkeys([pair[at] for pair in plan.pairs] + [str(a[field]) for a in attempts]))


def _run_questions(run: dict, plan: planning.Plan, attempts: list[dict]) -> list[dict]:
    repo = brain_score_repo()
    active = {q["id"]: q for q in repo.list_questions(run["set_id"])}
    out = []
    for question_id in _referenced(plan, attempts, 0, "question_id"):
        row = active.get(question_id) or repo.get_question(question_id)
        asked = plan.questions.get(question_id) or row or {}
        out.append(
            {"id": question_id, "question": str(asked.get("question") or ""), "removed": question_id not in active}
        )
    return out


def _run_personas(run: dict, plan: planning.Plan, attempts: list[dict]) -> list[dict]:
    repo = brain_score_repo()
    active = {p["id"]: p for p in repo.list_personas(run["set_id"])}
    out = []
    for persona_id in _referenced(plan, attempts, 1, "persona_id"):
        row = active.get(persona_id) or repo.get_persona(persona_id) or {}
        out.append({"id": persona_id, "label": row.get("label"), "removed": persona_id not in active})
    return out


def run_ended(run: dict) -> bool:
    return run["status"] not in ACTIVE_STATUSES


def attempt_or_404(attempt_id: str) -> dict:
    found = brain_score_repo().get_attempt(attempt_id)
    if found is None:
        raise BrainScoreRefusal(404, "attempt_not_found", "There is no Brain Score answer with this id.")
    return found


def persona_user_id(persona_id: str) -> str | None:
    persona = brain_score_repo().get_persona(persona_id)
    return persona["user_id"] if persona else None


def may_view(user: dict, persona_id: str, cache: dict[str, bool] | None = None) -> bool:
    if cache is not None and persona_id in cache:
        return cache[persona_id]
    owner = persona_user_id(persona_id)
    shown = owner is not None and access.visible_fields(user["id"], owner)
    if cache is not None:
        cache[persona_id] = shown
    return shown


def expectation_at(question_id: str, persona_id: str, version: int | None) -> dict | None:
    repo = brain_score_repo()
    current = repo.get_expectation(question_id, persona_id)
    if current is None or version is None or int(current["version"]) == version:
        return current
    return next((h for h in repo.expectation_history(current["id"]) if int(h["version"]) == version), None)


def _result_text(result: Any) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if isinstance(result, list):
        texts = [b["text"] for b in result if isinstance(b, dict) and isinstance(b.get("text"), str)]
        if texts:
            return "\n".join(texts)
    return json.dumps(result, ensure_ascii=False, default=str)


def _message_events(message: Any) -> list[dict]:
    base = {"ts": message.created_at.isoformat() if message.created_at else None, "uuid": message.id}
    if not message.parts:
        text = message.content or ""
        return [{**base, "kind": "text", "role": message.role, "text": text, "model": message.model}] if text else []
    events: list[dict] = []
    for part in message.parts:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            events.append({**base, "kind": "text", "role": message.role, "text": part["text"], "model": message.model})
        elif part.get("type") == "tool":
            name = part.get("tool") or part.get("name")
            events.append(
                {
                    **base,
                    "kind": "tool_use",
                    "tool_name": name,
                    "tool_use_id": part.get("tool_use_id"),
                    "input": part.get("args"),
                }
            )
            if part.get("state") in _TOOL_DONE:
                events.append(
                    {
                        **base,
                        "kind": "tool_result",
                        "tool_name": name,
                        "tool_use_id": part.get("tool_use_id"),
                        "text": _result_text(part.get("result")),
                        "is_error": part.get("state") == "output-error" or bool(part.get("is_error")),
                    }
                )
    return events


def _transcript(chat_id: str | None) -> list[dict] | None:
    if not chat_id:
        return None
    messages = chat_message_repo().list_messages(chat_id, limit=TRANSCRIPT_MAX)
    if not messages:
        return None
    return [event for message in messages for event in _message_events(message)]


def _usd_or_none(value: Any) -> float | None:
    return None if value is None else float(Decimal(str(value)))


def graded_expectation(attempt: dict) -> dict | None:
    run = run_or_404(attempt["run_id"])
    key = planning.pair_key(attempt["question_id"], attempt["persona_id"])
    return expectation_at(attempt["question_id"], attempt["persona_id"], plan_of(run).expectation_versions.get(key))


def attempt_view(attempt_id: str, *, user: dict) -> dict:
    attempt = attempt_or_404(attempt_id)
    run = run_or_404(attempt["run_id"])
    key = planning.pair_key(attempt["question_id"], attempt["persona_id"])
    version = plan_of(run).expectation_versions.get(key)
    out: dict[str, Any] = {
        "id": attempt["id"],
        "run_id": attempt["run_id"],
        "question_id": attempt["question_id"],
        "persona_id": attempt["persona_id"],
        "repeat_index": attempt["repeat_index"],
        "status": attempt["status"],
        "answer_grade": attempt["answer_grade"],
        "original_answer_grade": attempt["original_answer_grade"],
        "path_grade": attempt["path_grade"],
        "points": attempt["points"],
        "leak": bool(attempt["leak"]),
        "steps": attempt["steps"],
        "cost_usd": _usd_or_none(attempt["cost_usd"]),
        "drift_state": attempt["drift_state"],
        "drift_decided_by": attempt["drift_decided_by"],
        "drift_decided_at": attempt["drift_decided_at"],
        "expectation_version": version,
        "review_proposal_id": attempt["review_proposal_id"] if attempt["review_proposal_id"] != "pending" else None,
        "error": attempt["error"],
        "started_at": attempt["started_at"],
        "finished_at": attempt["finished_at"],
    }
    if not may_view(user, attempt["persona_id"]):
        out["content_hidden"] = True
        return out
    expectation = expectation_at(attempt["question_id"], attempt["persona_id"], version)
    detail = attempt["answer_detail"] if isinstance(attempt["answer_detail"], dict) else {}
    leaked = detail.get("leaked")
    out.update(
        {
            "expected_text": expectation["expected_text"] if expectation else None,
            "answer": attempt["answer"],
            "leaked": [str(x) for x in leaked] if isinstance(leaked, list) else [],
            "transcript": _transcript(attempt["chat_id"]),
            "tools": attempt["tools"],
            "drift": attempt["drift"],
            "diagnosis": attempt["diagnosis"],
            "error_message": attempt.get("error_message"),
        }
    )
    return out


def _number_style(body: str, grouped: bool) -> tuple[str | None, str]:
    marks = [ch for ch in body if not ch.isdigit()]
    if not marks:
        return None, "."
    if not grouped:
        return None, marks[0]
    group = marks[0]
    if marks[-1] != group:
        return group, marks[-1]
    return group, "," if group == "." else "."


def _body_value(body: str, group: str | None, decimal: str) -> Decimal:
    plain = body.replace(group, "") if group else body
    return Decimal(plain.replace(decimal, "."))


def _formatted(value: Decimal, group: str | None, decimal: str) -> str:
    text = format(value.normalize(), "f")
    integer, _, frac = text.partition(".")
    if group:
        integer = f"{int(integer):,}".replace(",", group)
    return integer + (decimal + frac if frac else "")


def _rewritten_span(amount: Amount, new_value: Decimal) -> str | None:
    if (new_value < 0) != (amount.value < 0):
        return None
    body = _BODY.search(amount.raw)
    if body is None:
        return None
    group, decimal = _number_style(body.group(), amount.grouped)
    try:
        written = _body_value(body.group(), group, decimal)
    except InvalidOperation:
        return None
    if written == 0:
        return None
    factor = abs(amount.value) / written
    shown = _formatted(abs(new_value) / factor, group, decimal)
    return amount.raw[: body.start()] + shown + amount.raw[body.end() :]


def _rewrite(text: str, old_value: Decimal, new_value: Decimal) -> str | None:
    amounts = find_amounts(text)
    spans = [a for a in amounts if a.value == old_value]
    if len(spans) != 1:
        return None
    replaced = _rewritten_span(spans[0], new_value)
    if replaced is None:
        return None
    out = text[: spans[0].start] + replaced + text[spans[0].end :]
    expected = [new_value if a.start == spans[0].start else a.value for a in amounts]
    if [a.value for a in find_amounts(out)] != expected:
        return None
    return out


def _cannot_rewrite() -> BrainScoreRefusal:
    return BrainScoreRefusal(
        409,
        "cannot_rewrite_expected",
        "Edit the expected answer by hand: the old figure is not in it exactly once.",
    )


def _cannot_read_figures() -> BrainScoreRefusal:
    return BrainScoreRefusal(
        409,
        "cannot_rewrite_expected",
        "Edit the expected answer by hand: the changed figure of this answer can't be read.",
    )


def _label_not_in_checks() -> BrainScoreRefusal:
    return BrainScoreRefusal(
        409,
        "cannot_rewrite_expected",
        "Edit the expected answer by hand: the changed figure matches none of its checks, or more than one.",
    )


def _cannot_write_figure() -> BrainScoreRefusal:
    return BrainScoreRefusal(
        409,
        "cannot_rewrite_expected",
        "Edit the expected answer by hand: the new figure can't be written in place of the old one.",
    )


def _stale() -> BrainScoreRefusal:
    return BrainScoreRefusal(
        409,
        "stale_expectation",
        "The expected answer changed since this run. Open the answer again and decide on the newer version.",
    )


def _already_decided() -> BrainScoreRefusal:
    return BrainScoreRefusal(409, "drift_already_decided", "Someone already decided on this changed answer.")


def _confirmation(attempt: dict, expectation_version: int) -> dict:
    drift = attempt["drift"]
    current = brain_score_repo().get_expectation(attempt["question_id"], attempt["persona_id"])
    if current is None or current.get("removed_at") is not None or int(current["version"]) != expectation_version:
        raise _stale()
    try:
        old_value = Decimal(str(drift["old_value"]))
        new_value = Decimal(str(drift["new_value"]))
    except (InvalidOperation, KeyError):
        raise _cannot_read_figures() from None
    checks = Checks.from_json(current["checks"])
    if sum(1 for v in checks.values if v.label == drift.get("label")) != 1:
        raise _label_not_in_checks()
    norm = unicodedata.normalize("NFC", current["expected_text"])
    if sum(1 for a in find_amounts(norm) if a.value == old_value) != 1:
        raise _cannot_rewrite()
    text = _rewrite(norm, old_value, new_value)
    if text is None:
        raise _cannot_write_figure()
    new_checks = replace(
        checks, values=[replace(v, value=new_value) if v.label == drift["label"] else v for v in checks.values]
    )
    return {
        "question_id": attempt["question_id"],
        "persona_id": attempt["persona_id"],
        "text": text,
        "checks": new_checks.to_json(),
        "summary": summarize(new_checks),
        "expected_version": expectation_version,
        "evidence_attempt_id": attempt["id"],
    }


def _next_finished(run: dict) -> dict | None:
    if run["status"] != "finished":
        return None
    repo = brain_score_repo()
    cursor: str | None = None
    newer: dict | None = None
    while True:
        page = repo.list_runs(run["set_id"], limit=RUNS_LIMIT_MAX, cursor=cursor)
        for row in page:
            if row["id"] == run["id"]:
                return newer
            if row["status"] == "finished":
                newer = row
        if len(page) < RUNS_LIMIT_MAX:
            return None
        cursor = page[-1]["id"]


def _rescore_after_decision(run: dict) -> None:
    for target in (run, _next_finished(run)):
        if target is None:
            continue
        try:
            rescore(target["id"])
        except Exception:
            logger.exception("brain_score: rescore after a drift decision failed for run %s", target["id"])


def decide_drift(
    attempt_id: str, *, user: dict, action: Literal["confirm", "reject"], expectation_version: int
) -> dict:
    repo = brain_score_repo()
    attempt = attempt_or_404(attempt_id)
    if not attempt["drift"]:
        raise BrainScoreRefusal(404, "no_drift", "This answer has no changed figure to decide on.")
    if attempt["drift_state"] != "open":
        raise _already_decided()
    if not may_view(user, attempt["persona_id"]):
        raise BrainScoreRefusal(
            403,
            "content_hidden",
            "You may not view as this person, so you can't decide on their answer.",
        )
    run = run_or_404(attempt["run_id"])
    weights = plan_of(run).weights
    if action == "reject":
        decided = repo.decide_drift(
            attempt_id, state="rejected", decided_by=user["id"], answer_grade="wrong", points=weights.wrong
        )
    else:
        write = _confirmation(attempt, expectation_version)
        try:
            decided = repo.confirm_drift(
                attempt_id,
                decided_by=user["id"],
                points=attempt_points("answer", "right", attempt["path_grade"] or "none", weights),
                **write,
            )
        except StaleExpectation:
            raise _stale() from None
    if not decided:
        raise _already_decided()
    _rescore_after_decision(run)
    log_safe(
        user_id=user["id"],
        action="brain_score.drift.decide",
        resource=f"brain_score_attempt:{attempt_id}",
        params={"attempt_id": attempt_id, "action": action, "expectation_version": expectation_version},
        result="success",
    )
    final = attempt_or_404(attempt_id)
    return {"attempt_id": attempt_id, "drift_state": final["drift_state"], "answer_grade": final["answer_grade"]}


def _comparable(run: dict, against: dict | None) -> bool:
    return (
        against is not None
        and run["status"] == "finished"
        and against["status"] == "finished"
        and run["set_id"] == against["set_id"]
        and run["plan_hash"] == against["plan_hash"]
        and run["score"] is not None
        and against["score"] is not None
    )


def _evidence(repeats: list[dict], grade: str | None) -> dict:
    ordered = sorted(repeats, key=lambda a: a["repeat_index"])
    return next((a for a in ordered if a.get("answer_grade") == grade), ordered[0])


def _evidence_answers(run_id: str, pairs: list[PairResult]) -> dict[tuple[str, str], str | None]:
    grades = {(p.question_id, p.persona_id): p.answer_grade for p in pairs}
    slots: dict[tuple[str, str], list[dict]] = {}
    for attempt in brain_score_repo().list_attempts(run_id):
        slots.setdefault((attempt["question_id"], attempt["persona_id"]), []).append(attempt)
    return {key: _evidence(repeats, grades.get(key))["answer"] for key, repeats in slots.items()}


def compare_runs(run_id: str, against: str | None, *, user: dict) -> dict:
    run = run_or_404(run_id)
    other = run_or_404(against) if against else _previous_finished(run)
    comparable = _comparable(run, other)
    changes: list[dict] = []
    if comparable and other is not None:
        earlier = _run_pairs(other)
        before = {(p.question_id, p.persona_id): p for p in earlier}
        after = _run_pairs(run)
        old_answers, new_answers = _evidence_answers(other["id"], earlier), _evidence_answers(run_id, after)
        visible: dict[str, bool] = {}
        for pair in after:
            key = (pair.question_id, pair.persona_id)
            previous = before.get(key)
            if previous is None or previous.answer_grade == pair.answer_grade:
                continue
            change: dict[str, Any] = {
                "question_id": pair.question_id,
                "persona_id": pair.persona_id,
                "from": previous.answer_grade,
                "to": pair.answer_grade,
            }
            if may_view(user, pair.persona_id, visible):
                change["from_answer"] = old_answers.get(key)
                change["to_answer"] = new_answers.get(key)
            else:
                change["content_hidden"] = True
            changes.append(change)
    return {
        "comparable": comparable,
        "run": run_row(run),
        "against": run_row(other) if other is not None else None,
        "changes": changes,
    }
