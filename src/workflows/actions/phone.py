from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from src.repositories.workflow_engine_pg import digest_of as payload_digest
from src.workflows import contracts as contract_registry
from src.workflows.actions import disclosure
from src.workflows.actions.common import (
    BINDING_REF,
    binding_value,
    build_plan,
    contract_for,
    reauthorize,
    rendered_input,
    require_switch,
    verify_destinations,
)
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.engine.executors import (
    AsyncObservation,
    AttemptRef,
    AuthorityVerdict,
    EffectPlan,
    SendResult,
    StepContext,
)
from src.workflows.engine.status import deadline_after

PHONE_CONTRACT = "phone.call"
MAX_QUESTIONS = 5
MAX_QUESTION_CHARS = 300
MAX_BRIEF_CHARS = 2000
LANGUAGES = ("cs", "en")
OBSERVE_POLL_S = 30
KNOWN_INPUTS = {"to", "agent", "questions", "brief", "language"}


def require_phone_switch() -> None:
    from app.switches import switch_value

    if not switch_value(contract_registry.PHONE_SWITCH):
        raise ActionBlocked("phone calls from workflows are switched off", code="feature_disabled")
    if not switch_value("voice_calls"):
        raise ActionBlocked("voice calls are switched off", code="feature_disabled")


def _repo() -> Any:
    from src.repositories import voice_outbound_calls_repo

    return voice_outbound_calls_repo()


def _text(rendered: Mapping[str, Any], key: str, limit: int) -> str:
    value = rendered.get(key)
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ActionRefused(f"{key!r} must be text", code="invalid_input")
    if len(value) > limit:
        raise ActionRefused(f"{key!r} is over {limit} characters", code="invalid_input")
    return value.strip()


def _questions(rendered: Mapping[str, Any]) -> list[str]:
    raw = rendered.get("questions")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_QUESTIONS:
        raise ActionRefused(f"'questions' takes 1 to {MAX_QUESTIONS} questions", code="invalid_input")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip() or "\x00" in item or len(item) > MAX_QUESTION_CHARS:
            raise ActionRefused(
                f"every question is text of at most {MAX_QUESTION_CHARS} characters", code="invalid_input"
            )
        out.append(item.strip())
    return out


def _agent(ctx: StepContext) -> dict[str, Any]:
    from src.workflows import rights

    declared = ctx.body.get("input")
    raw = declared.get("agent") if isinstance(declared, Mapping) else None
    match = BINDING_REF.match(raw) if isinstance(raw, str) else None
    slug = binding_value(ctx.bindings, match.group(1), ("agent",)) if match else None
    if slug is None:
        raise ActionRefused("'agent' must be a $bindings.<name> of kind agent", code="agent_not_bound")
    result, agent = rights.agent_rights(ctx.owner_user_id, slug)
    if not result.ok or agent is None:
        raise ActionBlocked(result.message, code=result.code)
    return dict(agent)


def _limits() -> dict[str, Any]:
    from src.voice.config import voice_config
    from src.voice.outbound import reservation_bound

    config = voice_config()
    seconds = config.max_call_minutes * 60
    return {"max_call_seconds": seconds, "max_cost_usd": str(reservation_bound(config.model, seconds))}


def _effective_voice(agent_id: str) -> str:
    from src.repositories import agent_voice_settings_repo
    from src.voice.config import voice_config

    settings = agent_voice_settings_repo().get(agent_id)
    return str(settings.get("voice_name") or voice_config().default_voice)


def render_disclosures(
    values: Mapping[str, Any], language: str, agent_name: str, owner_name: str, *, legacy: bool = False
) -> dict[str, Any]:
    from src.voice.gender import voice_gender
    from src.voice.outbound_prompt import disclosure_text, disclosure_with_check

    voice_name = values.get("voice_name")
    check = (
        disclosure_with_check(language, voice_gender(str(voice_name)), agent_name, owner_name, legacy=legacy)
        if voice_name
        else None
    )
    return {
        "language": language,
        "plain": disclosure_text(language, agent_name, owner_name, legacy=legacy),
        "check": check,
    }


def pinned_disclosures(values: Mapping[str, Any], language: str, agent_name: str, owner_name: str) -> dict[str, Any]:
    stored = values.get("disclosure_texts")
    if isinstance(stored, dict) and stored.get("language") == language:
        return stored
    return render_disclosures(values, language, agent_name, owner_name, legacy="disclosure_texts" not in values)


def voice_content(values: Mapping[str, Any], language: str, agent_name: str, owner_name: str) -> dict[str, str]:
    from src.voice.gender import voice_gender

    voice_name = values.get("voice_name")
    if not voice_name:
        return {}
    texts = pinned_disclosures(values, language, agent_name, owner_name)
    return {
        "voice_name": str(voice_name),
        "voice_gender": voice_gender(str(voice_name)),
        "disclosure": str(texts["check"]),
    }


def pinned(ctx: StepContext, current: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    from src.repositories import workflow_engine_repo

    repo = workflow_engine_repo()
    step = repo.get_step(ctx.step_run_id)
    stored = ((step or {}).get("decision") or {}).get("phone_pins")
    if isinstance(stored, dict):
        return stored
    values = current()
    repo.merge_step_decision(ctx.root_run_id, ctx.step_run_id, {"phone_pins": values}, fence=ctx.fence)
    return values


def fresh_plan(ctx: StepContext) -> EffectPlan:
    from src.repositories import users_repo
    from src.voice.enrolment import normalize_e164
    from src.voice.outbound_prompt import clean_name

    require_switch()
    require_phone_switch()
    contract = contract_for(ctx)
    rendered = rendered_input(ctx)
    unknown = sorted(set(rendered) - KNOWN_INPUTS)
    if unknown:
        raise ActionRefused(f"phone.call takes no input {unknown[0]!r}", code="invalid_input")
    destinations = verify_destinations(contract, ctx, rendered)
    try:
        number = normalize_e164(destinations[0].value)
    except ValueError as exc:
        raise ActionRefused("the number is not an E.164 phone number", code="invalid_phone_number") from exc
    if number != destinations[0].value:
        raise ActionRefused("the number must be written in E.164 form without spaces", code="invalid_phone_number")
    language = rendered.get("language")
    if language not in LANGUAGES:
        raise ActionRefused("'language' is cs or en", code="invalid_input")
    questions = _questions(rendered)
    brief = _text(rendered, "brief", MAX_BRIEF_CHARS)
    agent = _agent(ctx)
    owner = users_repo().get_by_id(ctx.owner_user_id)

    def current() -> dict[str, Any]:
        fresh = {
            "owner_name": clean_name(str((owner or {}).get("name") or (owner or {}).get("email") or ctx.owner_user_id)),
            "agent_name": clean_name(str(agent.get("name") or agent.get("slug") or "")),
            "limits": _limits(),
            "voice_name": _effective_voice(str(agent["id"])),
        }
        fresh["disclosure_texts"] = render_disclosures(
            fresh, str(language), str(fresh["agent_name"]), str(fresh["owner_name"])
        )
        return fresh

    values = pinned(ctx, current)
    owner_name = str(values["owner_name"])
    agent_name = str(values["agent_name"])
    disclosure.enforce(ctx, contract, destinations)
    content = {
        "to": number,
        "agent": str(agent.get("slug") or ""),
        "agent_id": str(agent["id"]),
        "agent_name": agent_name,
        "represented_owner": {"id": ctx.owner_user_id, "name": owner_name},
        "questions": questions,
        "brief": brief,
        "language": language,
        "disclosure": pinned_disclosures(values, str(language), agent_name, owner_name)["plain"],
        "limits": values["limits"],
    }
    content.update(voice_content(values, str(language), agent_name, owner_name))
    return build_plan(ctx, contract, content=content, destination={"to": number})


def stored_plan(row: Mapping[str, Any]) -> EffectPlan:
    stored = row["plan"]
    return EffectPlan(
        contract_name=str(stored["contract"]),
        effect="write",
        retry="once",
        payload=dict(stored["payload"]),
        destination=dict(stored["destination"]),
        evidence=dict(stored["evidence"]) if stored.get("evidence") is not None else None,
        policy=dict(stored["policy"]) if stored.get("policy") is not None else None,
    )


def plan_snapshot(plan: EffectPlan) -> dict[str, Any]:
    return {
        "contract": plan.contract_name,
        "payload": dict(plan.payload),
        "destination": dict(plan.destination),
        "evidence": dict(plan.evidence) if plan.evidence is not None else None,
        "policy": dict(plan.policy) if plan.policy is not None else None,
    }


def remaining_seconds(ctx: StepContext) -> int | None:
    from src.repositories import workflow_engine_repo

    now = datetime.now(UTC)
    limits: list[float] = []
    if ctx.deadline_at is not None:
        limits.append((ctx.deadline_at - now).total_seconds())
    definition, _ = disclosure.pinned_definition(ctx)
    minutes = (definition.get("budget") or {}).get("minutes")
    root = workflow_engine_repo().get_run(ctx.root_run_id)
    started = (root or {}).get("started_at")
    run_deadline = deadline_after(started, minutes)
    if run_deadline is not None:
        limits.append((run_deadline - now).total_seconds())
    return int(min(limits)) if limits else None


def affordable_seconds(ctx: StepContext) -> int | None:
    from src.repositories import workflow_budget_repo, workflow_engine_repo
    from src.voice.config import voice_config
    from src.voice.outbound import affordable_seconds as compute

    root = workflow_engine_repo().get_run(ctx.root_run_id)
    cap = (root or {}).get("budget_cap_usd")
    if cap is None:
        return None
    config = voice_config()
    committed = workflow_budget_repo().committed(ctx.root_run_id)
    return compute(config.model, Decimal(str(cap)), Decimal(str(committed)), config.max_call_minutes)


class PhoneCall:
    def plan(self, ctx: StepContext) -> EffectPlan:
        existing = _repo().get_by_key(ctx.root_run_id, ctx.invocation_key)
        if existing is not None:
            return stored_plan(existing)
        return fresh_plan(ctx)

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        from src.workflows import rights
        from src.workflows.actions.common import authorize_resources

        if _repo().get_by_key(ctx.root_run_id, ctx.invocation_key) is not None:
            if not rights.user_is_active(ctx.owner_user_id):
                return AuthorityVerdict(False, "the workflow's owner is not an active account")
            return AuthorityVerdict(True, credential_subject_user_id=ctx.owner_user_id)
        return authorize_resources(plan, ctx, connection=None, resources=(str(plan.destination["to"]),))

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {
            "call_id": f"sim-{payload_digest(plan.payload)[7:23]}",
            "outcome": "unknown",
            "provider_status": None,
            "summary": None,
            "quotes": [],
            "transcript_url": None,
            "duration_s": None,
            "processing_failed": False,
            "placement_uncertain": False,
        }

    def approved_by_a_person(self, plan: EffectPlan, attempt: AttemptRef) -> bool:
        from src.repositories import workflow_approvals_repo

        digest = payload_digest(plan.payload)
        for approval in workflow_approvals_repo().for_invocation(attempt.invocation_id):
            if (
                approval.get("policy") == "person"
                and approval.get("decided_via") == "person"
                and approval.get("state") == "consumed"
                and approval.get("consumed_by_attempt_id") == attempt.attempt_id
                and approval.get("payload_hash") == digest
            ):
                return True
        return False

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        from src.voice.outbound import OutboundRefusal, PlacementRequest, place

        try:
            fresh = fresh_plan(ctx)
            if payload_digest(fresh.payload) != payload_digest(plan.payload) or payload_digest(
                fresh.destination
            ) != payload_digest(plan.destination):
                raise ActionBlocked("the call changed between planning and dialling", code="plan_changed")
            reauthorize(plan, ctx, self.authorize(plan, ctx))
            if not self.approved_by_a_person(plan, attempt):
                raise ActionRefused(
                    "no person's approval of exactly this call is recorded, so nothing is dialled",
                    code="approval_missing",
                )
            request = PlacementRequest(
                root_run_id=ctx.root_run_id,
                run_id=ctx.run_id,
                step_run_id=ctx.step_run_id,
                invocation_id=attempt.invocation_id,
                invocation_key=ctx.invocation_key,
                owner_user_id=ctx.owner_user_id,
                agent_id=str(plan.payload["input"]["agent_id"]),
                to_e164=str(plan.destination["to"]),
                brief=str(plan.payload["input"]["brief"]),
                questions=list(plan.payload["input"]["questions"]),
                language=str(plan.payload["input"]["language"]),
                payload_digest=payload_digest(plan.payload),
                plan=plan_snapshot(plan),
                remaining_workflow_s=remaining_seconds(ctx),
                affordable_s=affordable_seconds(ctx),
                max_call_seconds=int(plan.payload["input"]["limits"]["max_call_seconds"]),
                disclosure=str(plan.payload["input"]["disclosure"]),
            )
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        try:
            row = place(request, ctx.budget)
        except OutboundRefusal as refusal:
            if refusal.transient:
                raise ActionBlocked(refusal.message, code=refusal.code) from refusal
            return SendResult("rejected", error=refusal.message)
        return SendResult(
            "accepted",
            output={"call_id": row["id"], "state": row["state"]},
            provider_ref=str(row["id"]),
            response_digest=payload_digest({"call_id": row["id"], "state": row["state"]}),
        )

    def observe(self, ctx: StepContext, plan: EffectPlan) -> AsyncObservation:
        from src.voice.outbound import observe

        row = _repo().get_by_key(ctx.root_run_id, ctx.invocation_key)
        if row is None:
            return AsyncObservation("failed", error="the call record is missing")
        row = observe(row)
        if row["state"] in ("done", "failed") and row.get("result") is not None:
            return AsyncObservation("done", output=dict(row["result"]))
        if row["state"] == "cancelled":
            return AsyncObservation("failed", error="the call was cancelled")
        return AsyncObservation(
            "pending",
            resume_at=datetime.now(UTC) + timedelta(seconds=OBSERVE_POLL_S),
            detail={"call_id": row["id"], "state": row["state"]},
        )

    def cancel(self, ctx: StepContext) -> bool:
        from src.voice.outbound import request_cancel

        row = _repo().get_by_key(ctx.root_run_id, ctx.invocation_key)
        if row is None:
            return True
        stopped = request_cancel(row)
        fresh = _repo().get(str(row["id"])) or row
        reservation = fresh.get("reservation_id")
        if reservation and ctx.budget is not None:
            if fresh["state"] == "cancelled" and not fresh.get("submitted_at"):
                ctx.budget.release(str(reservation))
                _repo().mark_cost_settled(str(row["id"]), datetime.now(UTC))
            else:
                ctx.budget.mark_unknown(str(reservation))
        return stopped

    def confirm_stopped(self, ctx: StepContext) -> bool:
        row = _repo().get_by_key(ctx.root_run_id, ctx.invocation_key)
        return row is None or row["state"] in ("cancelled", "done", "failed", "ended", "result_pending")


def executors() -> dict[str, Any]:
    return {PHONE_CONTRACT: PhoneCall()}
