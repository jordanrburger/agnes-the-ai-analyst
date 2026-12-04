from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

from app.chat.copilot_policy import CopilotModelPolicy
from src.job_priority import PERSON_WAITING
from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

logger = logging.getLogger(__name__)
PARENT_PROTOCOL_VERSIONS = (2, 3)


def worker_model_policy(limits: dict[str, Any]) -> CopilotModelPolicy:
    from app.chat.copilot_background_policy import BACKGROUND_RUN_REASONING_EFFORT, validate_background_run_model

    if limits.get("reasoning_effort") != BACKGROUND_RUN_REASONING_EFFORT:
        raise BackgroundRunRefused("background_policy_invalid")
    try:
        model = validate_background_run_model(limits.get("model"))
    except ValueError as exc:
        raise BackgroundRunRefused("background_policy_invalid") from exc
    return CopilotModelPolicy(model, BACKGROUND_RUN_REASONING_EFFORT)


def enabled(config: Any = None) -> bool:
    from app.chat import agent_jobs, agent_run_cancel, durable_turns
    from app.chat.copilot_policy import copilot_enabled

    return bool(
        copilot_enabled(config)
        and durable_turns.enabled(config)
        and agent_jobs.durable_runs_enabled(config)
        and agent_run_cancel.enabled(config)
    )


def repository() -> Any:
    from src.repositories import copilot_background_runs_repo

    return copilot_background_runs_repo()


def parent_tools(session: Any, config: Any = None) -> dict[str, bool]:
    from app.chat.copilot_policy import background_parent_allowed

    if not enabled(config):
        return {}
    if background_parent_allowed(session, config=config):
        return {"copilot_background_runs": True}
    if (
        getattr(session, "model_provider", None) is not None
        and background_parent_allowed(session, config=config, check_chosen_provider=False)
        and repository().has_updatable_run(session.id)
    ):
        return {"copilot_background_updates": True}
    return {}


def worker_binding(session_id: str | None) -> dict[str, Any] | None:
    from src.repositories import use_pg

    return repository().get_for_session(session_id) if session_id and use_pg() else None


def job_binding(job_id: str) -> dict[str, Any] | None:
    from src.repositories import use_pg

    return repository().get_for_job(job_id) if use_pg() else None


def bind_session(job_id: str, session_id: str) -> None:
    if job_binding(job_id) is not None:
        repository().bind_session(job_id, session_id)


def dispatch_prompt(job_id: str, session_id: str, turn_id: str, prompt: str) -> str:
    return (
        repository().dispatch_prompt(job_id, session_id, turn_id, prompt) if job_binding(job_id) is not None else prompt
    )


def settle_initial_updates(job_id: str, session_id: str, turn_id: str, state: str) -> None:
    if job_binding(job_id) is not None:
        repository().settle_initial_updates(job_id, session_id, turn_id, state)


def session_spend(session_id: str) -> float:
    from app.api.broker_agent_policy import shared_session_spend_usd, usage_accumulator
    from src.repositories import llm_calls_repo

    local = llm_calls_repo().session_cost_usd(session_id) + usage_accumulator.buffered_session_cost(session_id)
    shared = shared_session_spend_usd(session_id)
    spent = max(local, shared) if shared is not None else local
    if not math.isfinite(spent) or spent < 0:
        raise BackgroundRunRefused("background_cost_unavailable")
    return spent


def _positive(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BackgroundRunRefused("background_config_invalid")
    try:
        number = float(value)
    except (ValueError, OverflowError) as exc:
        raise BackgroundRunRefused("background_config_invalid") from exc
    if not math.isfinite(number) or number <= 0:
        raise BackgroundRunRefused("background_config_invalid")
    return number


def _limits(agent_id: str, parent_id: str) -> dict[str, Any]:
    from app.agent_execution_policy import get_execution_policy, load_effective_profile
    from app.chat.copilot_background_policy import (
        BACKGROUND_RUN_REASONING_EFFORT,
        background_run_budget_usd,
        background_run_model,
        background_run_time_limit_seconds,
    )
    from app.worker.kinds import _agent_response_job_timeout_seconds
    from src.repositories import agents_repo

    profile = load_effective_profile(agent_id, strict=True) or {}
    try:
        fallback = background_run_budget_usd()
        model = background_run_model()
        time_limit = background_run_time_limit_seconds()
    except (ValueError, TypeError) as exc:
        raise BackgroundRunRefused("background_config_invalid") from exc
    pinned = (agents_repo().get_by_id(agent_id, include_managed=True) or {}).get("model")
    if pinned:
        from app.chat.copilot_policy import copilot_pin
        from app.chat.copilot_providers import configured_models

        effective = copilot_pin(pinned, configured_models()) or pinned
        model = worker_model_policy({"model": effective, "reasoning_effort": BACKGROUND_RUN_REASONING_EFFORT}).model
    caps = [_positive(fallback), _positive(get_execution_policy().run_budget_usd_ceiling)]
    root_budget = profile.get("run_budget_usd")
    if root_budget is not None:
        root_budget = _positive(root_budget)
        remaining = root_budget - sum(session_spend(s) for s in repository().cost_sessions(parent_id))
        if remaining <= 0:
            raise BackgroundRunRefused("run_budget_exhausted")
        caps.append(remaining)
    seconds = min(time_limit, _agent_response_job_timeout_seconds(agent_id))
    return {
        "budget_usd": min(caps),
        "root_budget_usd": root_budget,
        "deadline_at": (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat(),
        **CopilotModelPolicy(model, BACKGROUND_RUN_REASONING_EFFORT).as_dict(),
    }


def resolve_parent(
    ticket: dict[str, Any], expected_turn_id: str, *, check_chosen_provider: bool = True
) -> tuple[dict[str, Any], Any]:
    from app.chat.copilot_policy import background_parent_allowed
    from app.chat.session_status import read_executing_turn
    from app.chat.turn_context import read_turn
    from src.repositories import chat_session_repo, chat_turns_repo

    if not enabled() or ticket.get("scope") != "main":
        raise BackgroundRunRefused("background_unavailable")
    parent = chat_session_repo().get_session(ticket.get("session_id"))
    if parent is None or parent.relay_protocol_version not in PARENT_PROTOCOL_VERSIONS:
        raise BackgroundRunRefused("background_parent_inactive")
    turn = read_turn(parent.id)
    owner = chat_turns_repo().get_owner(parent.id)
    if (
        turn is None
        or not background_parent_allowed(
            parent, caller_user_id=turn.user_id, check_chosen_provider=check_chosen_provider
        )
        or not turn.is_open()
        or turn.turn_id != read_executing_turn(parent.id)
        or owner is None
        or not turn.user_id
        or turn.turn_id != expected_turn_id
    ):
        raise BackgroundRunRefused("background_parent_inactive")
    return {
        "parent_session_id": parent.id,
        "parent_turn_id": turn.turn_id,
        "actor_user_id": turn.user_id,
        "agent_id": parent.agent_id,
        "owner_gateway": owner["owner_gateway"],
        "owner_generation": owner["generation"],
        "sandbox_id": parent.sandbox_id,
        "runner_pid": parent.runner_pid,
    }, parent


def _receipt(binding: dict[str, Any], *, replayed: bool) -> dict[str, Any]:
    return {
        "status": "admitted",
        "job_id": binding["job_id"],
        "run_id": binding["run_id"],
        "parent_session_id": binding["parent_session_id"],
        "budget_usd": binding["limits"]["budget_usd"],
        "deadline_at": binding["limits"]["deadline_at"],
        "replayed": replayed,
    }


def start(
    ticket: dict[str, Any], goal: str, invocation_id: str, expected_turn_id: str, authorize_ticket: Any = None
) -> dict[str, Any]:
    from app.chat import agent_jobs
    from app.instance_config import chat_message_max_chars

    if (
        not isinstance(goal, str)
        or not goal.strip()
        or len(goal) > min(12000, chat_message_max_chars())
        or not isinstance(invocation_id, str)
        or not 1 <= len(invocation_id) <= 256
    ):
        raise BackgroundRunRefused("background_invalid_request")
    authority, parent = resolve_parent(ticket, expected_turn_id)
    repo = repository()
    digest = hashlib.sha256(goal.encode()).hexdigest()
    existing = repo.receipt(parent.id, authority["parent_turn_id"], invocation_id, digest)
    if existing is not None:
        return _receipt(existing, replayed=True)
    prompt = goal
    run = {
        "id": "run_" + uuid4().hex[:16],
        "agent_id": parent.agent_id,
        "owner_user_id": authority["actor_user_id"],
        "triggered_by_user_id": authority["actor_user_id"],
        "trigger_kind": "manual",
        "prompt": goal,
    }
    payload = {
        "mode": "fresh",
        "agent_id": parent.agent_id,
        "owner_user_id": authority["actor_user_id"],
        "owner_email": parent.user_email,
        "prompt": prompt,
        "origin": getattr(parent, "origin", None),
    }

    fresh_ticket = authorize_ticket() if authorize_ticket is not None else ticket
    fresh, _current_parent = resolve_parent(fresh_ticket, expected_turn_id)
    if fresh != authority:
        raise BackgroundRunRefused("background_parent_changed")
    limits = _limits(parent.agent_id, parent.id)

    def bind(conn: Any, created: dict[str, Any]) -> None:
        repo.bind_on(conn, created, authority, invocation_id, digest, limits)

    try:
        job = agent_jobs.create_job(
            payload,
            run=run,
            lock_key=repo.root_key(parent.id),
            in_txn=bind,
        )
    except BackgroundRunRefused as exc:
        if exc.code != "background_invocation_conflict":
            raise
        existing = repo.receipt(parent.id, authority["parent_turn_id"], invocation_id, digest)
        if existing is None:
            raise
        return _receipt(existing, replayed=True)
    if job is None:
        raise BackgroundRunRefused("background_admission_refused")
    binding = repo.get_for_job(job["id"])
    if binding is None:
        raise BackgroundRunRefused("background_binding_missing")
    return _receipt(binding, replayed=False)


def hold_worker_root(binding: dict[str, Any], idle_timeout_ms: int = 60000) -> Any:
    from app.agent_execution_policy import get_execution_policy, load_effective_profile
    from app.chat.copilot_background_policy import background_run_budget_usd
    from app.chat.copilot_policy import background_parent_allowed
    from src.repositories import chat_session_repo

    claim = repository().hold_root(binding, idle_timeout_ms)
    try:
        current = claim.snapshot
        parent = chat_session_repo().get_session(current["parent_session_id"])
        if not enabled() or not background_parent_allowed(
            parent, caller_user_id=current["actor_user_id"], check_chosen_provider=False
        ):
            raise BackgroundRunRefused("background_unavailable")
        limits = current["limits"]
        if datetime.now(UTC) >= datetime.fromisoformat(limits["deadline_at"]):
            raise BackgroundRunRefused("background_deadline_exhausted")
        worker_model_policy(limits)
        profile = load_effective_profile(current["agent_id"], strict=True) or {}
        try:
            live_cap = background_run_budget_usd()
        except (ValueError, TypeError) as exc:
            raise BackgroundRunRefused("background_config_invalid") from exc
        cap = min(
            _positive(limits["budget_usd"]),
            _positive(live_cap),
            _positive(get_execution_policy().run_budget_usd_ceiling),
        )
        if sum(session_spend(s) for s in set(current["session_ids"])) >= cap:
            raise BackgroundRunRefused("run_budget_exhausted")
        root_caps = [
            _positive(v) for v in (limits.get("root_budget_usd"), profile.get("run_budget_usd")) if v is not None
        ]
        if root_caps and sum(session_spend(s) for s in repository().cost_sessions(current["parent_session_id"])) >= min(
            root_caps
        ):
            raise BackgroundRunRefused("run_budget_exhausted")
        return claim
    except BaseException:
        claim.release()
        raise


def hold_parent_root(session_id: str, idle_timeout_ms: int = 60000) -> Any:
    from app.agent_execution_policy import load_effective_profile
    from src.repositories import chat_session_repo

    claim = repository().hold_parent_root(session_id, idle_timeout_ms)
    try:
        parent = chat_session_repo().get_session(session_id)
        if parent is None:
            raise BackgroundRunRefused("background_parent_inactive")
        profile = load_effective_profile(parent.agent_id, strict=True) or {}
        caps = repository().active_root_budgets(session_id)
        if profile.get("run_budget_usd") is not None:
            caps.append(_positive(profile["run_budget_usd"]))
        if caps and sum(session_spend(s) for s in repository().cost_sessions(session_id)) >= min(caps):
            raise BackgroundRunRefused("run_budget_exhausted")
        return claim
    except BaseException:
        claim.release()
        raise


def worker_policy(session_id: str | None) -> dict[str, Any] | None:
    binding = worker_binding(session_id)
    if binding is None:
        return None
    claim = hold_worker_root(binding)
    try:
        return worker_model_policy(claim.snapshot["limits"]).as_dict()
    finally:
        claim.release()


def update(
    ticket: dict[str, Any], goal: str, invocation_id: str, expected_turn_id: str, authorize_ticket: Any = None
) -> dict[str, Any]:
    from app.instance_config import chat_message_max_chars

    if (
        not isinstance(goal, str)
        or not goal.strip()
        or len(goal) > min(12000, chat_message_max_chars())
        or not isinstance(invocation_id, str)
        or not 1 <= len(invocation_id) <= 256
    ):
        raise BackgroundRunRefused("background_invalid_request")
    authority, _parent = resolve_parent(ticket, expected_turn_id, check_chosen_provider=False)
    update_id = str(
        uuid5(
            NAMESPACE_URL,
            "copilot-background:"
            + authority["parent_session_id"]
            + ":"
            + authority["parent_turn_id"]
            + ":"
            + invocation_id,
        )
    )
    result = repository().add_update(
        authority, update_id, goal, authorize_ticket=authorize_ticket, max_prompt_chars=chat_message_max_chars()
    )
    if result["phase"] != "queued" and result["state"] == "requested":
        from app.chat.agent_run_cancel import _manager_and_loop, _on_loop

        manager, loop = _manager_and_loop()
        if manager is not None and loop is not None:
            _on_loop(loop, manager.deliver_background_update(result["job_id"], update_id))
    return update_receipt(result["job_id"], update_id)


def _public_update_receipt(run_id: str, update: dict[str, Any], outcome: Any = None) -> dict[str, Any]:
    result = {
        "update_id": update["update_id"],
        "run_id": run_id,
        "state": update["state"],
        "phase": "queued"
        if update["phase"] == "queued"
        else "initial"
        if update["phase"] == "initial_prompt"
        else "running",
    }
    if update.get("reason"):
        result["reason"] = update["reason"]
    if outcome is not None:
        reasons = {
            "too_late",
            "owner_changed",
            "delivery_unconfirmed",
            "unavailable",
            "outcome_not_recorded",
            "update_stopped",
        }
        result.update(
            state=outcome.status,
            reason=outcome.reason if outcome.reason in reasons else "unavailable" if outcome.reason else None,
            child_turn_id=outcome.turn_id,
        )
    return result


def update_receipt(job_id: str, update_id: str) -> dict[str, Any]:
    from app.chat.steering_state import steering_of
    from src.repositories import chat_message_repo

    repository().reconcile_updates(job_id)
    binding = repository().get_for_job(job_id)
    if binding is None:
        raise BackgroundRunRefused("background_binding_missing")
    update = next((u for u in binding["updates"] if u["update_id"] == update_id), None)
    if update is None:
        raise BackgroundRunRefused("background_update_missing")
    outcome = None
    if update.get("session_id"):
        message = chat_message_repo().get_message_by_client_msg_id(update["session_id"], "steer:" + update_id)
        outcome = steering_of(message) if message else None
        if (
            outcome is not None
            and outcome.status == "requested"
            and update.get("attempted_at")
            and datetime.now(UTC) - datetime.fromisoformat(update["attempted_at"]) > timedelta(seconds=30)
        ):
            from app.chat.steering_state import SteeringOutcome

            canonical = chat_message_repo().update_steering_outcome(
                update["session_id"], message.id, outcome.turn_id, update_id, "unconfirmed", "delivery_unconfirmed"
            )
            if canonical is not None:
                outcome = SteeringOutcome.model_validate(canonical)
    return _public_update_receipt(binding["run_id"], update, outcome)


def update_receipts_for_runs(run_ids: Sequence[str], agent_id: str, user_email: str) -> dict[str, list[dict[str, Any]]]:
    from app.chat.steering_state import SteeringOutcome, parse_steering
    from src.repositories import use_pg

    if not run_ids or not use_pg():
        return {}
    result = {}
    now = datetime.now(UTC)
    for binding in repository().receipt_bindings_for_runs(run_ids, agent_id, user_email):
        receipts = []
        for stored in binding["updates"]:
            update = dict(stored)
            if update["state"] == "requested" and binding["job_status"] not in ("queued", "running"):
                if update["phase"] in ("queued", "pending"):
                    update.update(state="rejected", reason="too_late")
                elif update["phase"] == "initial_prompt":
                    update.update(state="unconfirmed", reason="delivery_unconfirmed")
            message = binding["steering_receipts"].get(update["update_id"])
            outcome = (
                parse_steering(message["parts"], message["client_msg_id"], message["turn_id"]) if message else None
            )
            if (
                outcome is not None
                and outcome.status == "requested"
                and update.get("attempted_at")
                and now - datetime.fromisoformat(update["attempted_at"]) > timedelta(seconds=30)
            ):
                outcome = SteeringOutcome(
                    turn_id=outcome.turn_id,
                    client_msg_id=outcome.client_msg_id,
                    status="unconfirmed",
                    reason="delivery_unconfirmed",
                )
            receipts.append(_public_update_receipt(binding["run_id"], update, outcome))
        result[binding["run_id"]] = receipts
    return result


async def wake_update(job_id: str, update_id: str) -> None:
    from app.chat import inbound

    binding = await asyncio.to_thread(repository().get_for_job, job_id)
    if binding is not None and binding.get("current_session_id"):
        await inbound.publish_control(
            binding["current_session_id"], "background_update", extra={"job_id": job_id, "update_id": update_id}
        )


def cancel_children(parent: str, turn: str, actor: str) -> None:
    from app.chat.agent_run_cancel import request_cancel
    from src.repositories import use_pg

    if use_pg():
        for child in repository().stopped_children(parent, turn):
            request_cancel(child["run_id"], actor)


def delivery_for(job_id: str) -> dict[str, Any] | None:
    binding = job_binding(job_id)
    return (
        {
            "destination_type": "background_topic",
            "destination_id": binding["parent_session_id"],
            "payload": {"job_id": job_id, "run_id": binding["run_id"]},
        }
        if binding
        else None
    )


def wake_result_delivery(job_id: str) -> None:
    from src.repositories import jobs_repo

    if not enabled() or job_binding(job_id) is None:
        return
    job = jobs_repo().get(job_id)
    if job is not None and job["status"] in ("done", "failed"):
        jobs_repo().enqueue(
            "agent-job-deliveries", {}, priority=PERSON_WAITING, idempotency_key="agent-job-deliveries:" + job_id
        )


def _publish_result(binding: dict[str, Any], result: dict[str, Any]) -> None:
    from app.chat.frames import BackgroundResultReadyFrame
    from app.chat.session_status import status_channel
    from app.coordination.factory import coordination
    from src.repositories import chat_session_repo, users_repo
    from src.source_access.session_audience import may_read_repository

    parent = chat_session_repo().get_session(binding["parent_session_id"])
    actor = users_repo().get_by_id(binding["actor_user_id"])
    if (
        not enabled()
        or parent is None
        or actor is None
        or not actor.get("active")
        or parent.id != result["session_id"]
        or parent.user_email.lower() != str(actor.get("email") or "").lower()
        or not may_read_repository(parent.id, actor["id"])
    ):
        return
    frame = BackgroundResultReadyFrame(
        type="background_result_ready",
        chat_id=parent.id,
        message_id=result["message_id"],
        run_id=binding["run_id"],
    )
    coordination().publish(status_channel(actor["email"]), json.dumps(frame.model_dump()))


def _retry_here_possible(binding: dict[str, Any]) -> bool:
    from app.agent_execution_policy import load_effective_profile

    try:
        profile = load_effective_profile(binding["agent_id"], strict=True) or {}
        caps = [
            _positive(v)
            for v in ((binding.get("limits") or {}).get("root_budget_usd"), profile.get("run_budget_usd"))
            if v is not None
        ]
        if not caps:
            return True
        spent = sum(session_spend(s) for s in repository().cost_sessions(binding["parent_session_id"]))
        return spent < min(caps)
    except Exception:
        logger.warning("run budget for %s not readable", binding.get("parent_session_id"), exc_info=True)
        return False


def deliver_result(delivery: dict[str, Any]) -> str:
    from app.worker.kinds_agent_job_deliveries import DEFERRED, DELIVERED, PERMANENT
    from src.source_access.session_audience import may_read_repository

    binding = job_binding(delivery["job_id"])
    if (
        binding is None
        or delivery["destination_id"] != binding["parent_session_id"]
        or not may_read_repository(binding["parent_session_id"], binding["actor_user_id"])
    ):
        return PERMANENT
    try:
        repository().validate_result_parent(binding)
    except BackgroundRunRefused:
        return PERMANENT
    if not enabled():
        return DEFERRED
    try:
        result = repository().append_bound_result(binding["job_id"], retry_here=_retry_here_possible(binding))
    except BackgroundRunRefused:
        return PERMANENT
    if result is not None:
        try:
            _publish_result(binding, result)
        except Exception:
            logger.warning("background result notice failed for %s", binding["job_id"], exc_info=True)
    return DELIVERED if result is not None else PERMANENT


def owned_parent(session_id: str, agent: dict, user: dict) -> Any:
    from src.repositories import chat_session_repo, use_pg
    from src.source_access.session_audience import may_read_repository

    if not use_pg():
        return None
    parent = chat_session_repo().get_session(session_id)
    if (
        parent is None
        or parent.agent_id != agent["id"]
        or agent.get("owner_user_id") != user["id"]
        or agent.get("deleted_at") is not None
        or not user.get("active")
        or parent.user_email.lower() != str(user.get("email") or "").lower()
        or not may_read_repository(parent.id, user["id"])
    ):
        return None
    return parent


def owned_binding(run_id: str, agent: dict, user: dict) -> dict[str, Any] | None:
    from src.repositories import use_pg

    if not use_pg():
        return None
    binding = repository().get_for_run(run_id)
    if (
        binding is None
        or binding["actor_user_id"] != user["id"]
        or binding["agent_id"] != agent["id"]
        or owned_parent(binding["parent_session_id"], agent, user) is None
    ):
        return None
    return binding


def update_receipts(run_id: str, agent: dict, user: dict) -> list[dict[str, Any]]:
    binding = owned_binding(run_id, agent, user)
    return [update_receipt(binding["job_id"], u["update_id"]) for u in binding["updates"]] if binding else []


def hold_update_claim(
    binding: dict[str, Any], update_id: str, session_id: str, turn_id: str, generation: int, refs: tuple
) -> Any:
    from app.chat import routing
    from app.chat.copilot_routing import RoutingClaims
    from app.chat.session_status import read_executing_turn
    from src.repositories import agent_job_protocol_repo, chat_session_repo

    root = hold_worker_root(binding)
    claims = RoutingClaims(root)
    try:
        repository().verify_update_on(root.connection, root.snapshot, update_id, session_id, turn_id, generation)
        if read_executing_turn(session_id) != turn_id or root.snapshot["current_session_id"] != session_id:
            raise BackgroundRunRefused("background_too_late")
        runner = chat_session_repo().hold_runner_owner(
            session_id, owner_gateway=routing.this_gateway_id(), owner_generation=generation
        )
        if runner is None:
            raise BackgroundRunRefused("background_owner_changed")
        claims.claims.append(runner)
        if not runner.lock_ref(session_id, refs):
            raise BackgroundRunRefused("background_owner_changed")
        job = agent_job_protocol_repo().hold_routing_turn(
            session_id, turn_id, binding["agent_id"], routing.this_gateway_id()
        )
        if job is None or job.snapshot["job_id"] != binding["job_id"]:
            if job is not None:
                job.release()
            raise BackgroundRunRefused("background_too_late")
        claims.claims.append(job)
        return claims
    except BaseException:
        claims.release()
        raise
