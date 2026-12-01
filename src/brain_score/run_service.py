from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from app import instance_config
from app.version import APP_VERSION
from app.worker.registry import job_max_attempts
from src.audit_helpers import log_safe
from src.brain_score import plan as planning
from src.brain_score.service import BrainScoreRefusal, run_rows
from src.repositories import brain_score_repo, jobs_repo

ACTIVE_STATUSES = ("queued", "running")
RUNS_LIMIT_MAX = 100


def _set_or_404(set_id: str) -> dict:
    found = brain_score_repo().get_set(set_id)
    if found is None:
        raise BrainScoreRefusal(404, "set_not_found", "There is no Brain Score set with this id.")
    return found


def _run_or_404(run_id: str) -> dict:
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


def _active_run(set_id: str) -> dict | None:
    return next((r for r in brain_score_repo().list_runs(set_id) if r["status"] in ACTIVE_STATUSES), None)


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
    plan = planning.build_plan(set_id, caller_user_id=user["id"], persona_ids=chosen)
    if not plan.slots:
        raise _nothing_to_run(plan)
    if len(plan.slots) > planning.MAX_ANSWERS_PER_RUN:
        raise BrainScoreRefusal(
            422,
            "plan_too_large",
            f"A run asks at most {planning.MAX_ANSWERS_PER_RUN} answers; this one would ask {len(plan.slots)}. "
            "Choose fewer people or questions.",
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
        }
    key = idempotency_key or uuid4().hex
    active = _active_run(set_id)
    if active is not None and active.get("idempotency_key") != key:
        raise BrainScoreRefusal(
            409,
            "run_in_progress",
            "A run of this set is already going. Wait for it to end or cancel it.",
            run_id=active["id"],
        )
    run, created = repo.create_run(
        set_id,
        user["id"],
        token_kind,
        plan.to_json(),
        planning.plan_hash(plan),
        plan.estimate_usd,
        budget,
        key,
        APP_VERSION,
    )
    return _queued(run, user=user, created=created)


def cancel_run(run_id: str, *, user: dict) -> dict:
    _run_or_404(run_id)
    cancelled = brain_score_repo().transition_run(
        run_id, ACTIVE_STATUSES, "cancelled", stop_reason="cancelled", finished_at=datetime.now(UTC)
    )
    current = _run_or_404(run_id)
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
