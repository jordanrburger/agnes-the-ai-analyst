from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from src.personal_agent import prompt as wake_prompt
from src.personal_agent import spend
from src.personal_agent.batches import BUDGET_RETRY, Deferral, RunSummary, finalize, live_reason
from src.personal_agent.model_client import call_messages, input_bound, messages_client, usage_of
from src.personal_agent.owner_reads import OwnerReadError, OwnerReads, deps_still_valid, merge_deps
from src.personal_agent.settings import setting

log = logging.getLogger(__name__)

TOOL_RESULT_MAX_CHARS = 12000
MESSAGE_MAX_CHARS = 500
NOTE_MAX_CHARS = 800
SUMMARY_MAX_CHARS = 300
SUGGEST_CHAT_MAX_CHARS = 500
NOTES_IN_PROMPT = 20
SENT_IN_PROMPT = 10
SENT_LOOKBACK = timedelta(days=7)
LIVE_STOP_CODES = frozenset({"feature_off", "paused", "account_inactive", "audience"})
FIT_ROUNDS = 4
FIT_MIN_KEEP_CHARS = 400
CUT_NOTE = " [cut to fit this wake's input limit; read a smaller part with artifact_read offset and limit]"


@dataclass
class _Stop:
    deferral: Deferral | None = None
    complete: bool = False


@dataclass
class _Context:
    user_id: str
    batch_id: str
    token: str
    reads: OwnerReads
    events: dict[str, dict[str, Any]]
    context_deps: list[dict[str, Any]]
    tool_calls: int = 0
    staged: int = 0
    stop: Deferral | None = None


def _clip(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _as_json(payload: Any) -> str:
    return json.dumps(payload, default=str, ensure_ascii=False)[:TOOL_RESULT_MAX_CHARS]


def shrunk(content: str, rounds: int) -> str:
    keep = max(len(content) >> rounds, FIT_MIN_KEEP_CHARS)
    if len(content) <= keep:
        return content
    return content[:keep] + CUT_NOTE


def _shrunk_results(results: list[dict[str, Any]], rounds: int) -> list[dict[str, Any]]:
    return [{**result, "content": shrunk(str(result["content"]), rounds)} for result in results]


def _resolve(ctx: _Context, artifact_ref: Any, event_ids: list[str]) -> tuple[str, list[dict[str, Any]]]:
    resolved = ctx.reads.get(str(artifact_ref or ""))
    artifact_id = str(resolved["artifact_id"])
    chosen = []
    for event_id in event_ids:
        event = ctx.events.get(str(event_id))
        if event is None or str(event["artifact_id"]) != artifact_id:
            raise OwnerReadError("unknown_event")
        chosen.append(event)
    return artifact_id, chosen


def _stage(ctx: _Context, kind: str, key: str, payload: dict[str, Any], artifact_id: str) -> str:
    from src.repositories import personal_agent_batches_repo

    staged = personal_agent_batches_repo().stage_intent(
        ctx.batch_id,
        ctx.token,
        intent_id=f"pai_{uuid4().hex}",
        kind=kind,
        semantic_key=key,
        payload=payload,
        deps=merge_deps(ctx.reads.deps_for(artifact_id), ctx.context_deps),
    )
    if not staged:
        raise OwnerReadError("claim_lost")
    ctx.staged += 1
    return _as_json({"ok": True})


def _message_owner(ctx: _Context, args: dict[str, Any]) -> str:
    event_ids = sorted({str(e) for e in args.get("event_ids") or []})
    text = _clip(args.get("text"), MESSAGE_MAX_CHARS)
    if not event_ids or not text:
        raise OwnerReadError("invalid_arguments")
    artifact_id, chosen = _resolve(ctx, args.get("artifact_id"), event_ids)
    payload = {
        "artifact_id": artifact_id,
        "event_ids": event_ids,
        "event_positions": sorted(int(event["position"]) for event in chosen),
        "text": text,
        "importance": "high" if args.get("importance") == "high" else "normal",
        "url": chosen[0].get("artifact_url"),
    }
    suggestion = _clip(args.get("suggest_chat"), SUGGEST_CHAT_MAX_CHARS)
    if suggestion:
        payload["suggest_chat"] = suggestion
    return _stage(ctx, "message", f"{artifact_id}:{','.join(event_ids)}", payload, artifact_id)


def _digest_add(ctx: _Context, args: dict[str, Any]) -> str:
    event_id = str(args.get("event_id") or "")
    summary = _clip(args.get("summary"), SUMMARY_MAX_CHARS)
    if not event_id or not summary:
        raise OwnerReadError("invalid_arguments")
    artifact_id, chosen = _resolve(ctx, args.get("artifact_id"), [event_id])
    payload = {
        "artifact_id": artifact_id,
        "event_id": event_id,
        "event_positions": [int(chosen[0]["position"])],
        "summary": summary,
    }
    return _stage(ctx, "digest", event_id, payload, artifact_id)


def _note(ctx: _Context, args: dict[str, Any]) -> str:
    text = _clip(args.get("text"), NOTE_MAX_CHARS)
    if not text:
        raise OwnerReadError("invalid_arguments")
    artifact_id, _ = _resolve(ctx, args.get("artifact_id"), [])
    return _stage(ctx, "note", artifact_id, {"artifact_id": artifact_id, "text": text}, artifact_id)


def _dispatch(ctx: _Context, name: str, args: dict[str, Any]) -> str:
    if name not in wake_prompt.TOOL_NAMES:
        return _as_json({"error": "unknown_tool"})
    try:
        artifact_ref = str(args.get("artifact_id") or "")
        if name == "artifact_get":
            return _as_json(ctx.reads.get(artifact_ref))
        if name == "artifact_read":
            kwargs: dict[str, Any] = {}
            for key in ("offset", "limit", "version"):
                if isinstance(args.get(key), int) and not isinstance(args.get(key), bool):
                    kwargs[key] = args[key]
            return _as_json(ctx.reads.read(artifact_ref, **kwargs))
        if name == "artifact_diff":
            return _as_json(ctx.reads.diff(artifact_ref, int(args["older"]), int(args["newer"])))
        if name == "artifact_comments":
            return _as_json(ctx.reads.comments(artifact_ref))
        if name == "artifact_versions":
            return _as_json(ctx.reads.versions(artifact_ref))
        if name == "message_owner":
            return _message_owner(ctx, args)
        if name == "digest_add":
            return _digest_add(ctx, args)
        return _note(ctx, args)
    except OwnerReadError as exc:
        if exc.code in LIVE_STOP_CODES:
            ctx.stop = Deferral(exc.code)
        return _as_json({"error": exc.code})
    except (TypeError, ValueError, KeyError):
        return _as_json({"error": "invalid_arguments"})


def _block_dicts(response: Any) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for block in getattr(response, "content", None) or []:
        kind = getattr(block, "type", None)
        if kind == "text":
            blocks.append({"type": "text", "text": str(block.text)})
        elif kind == "tool_use":
            blocks.append({"type": "tool_use", "id": block.id, "name": block.name, "input": dict(block.input or {})})
    return blocks


def _load_events(user_id: str, batch: dict[str, Any]) -> list[dict[str, Any]]:
    from src.artifacts.feed import authorized_feed
    from src.personal_agent.batches import FEED_LIMIT
    from src.repositories import users_repo

    row = users_repo().get_by_id(user_id)
    if row is None:
        return []
    members = {int(p) for p in batch["event_positions"]}
    feed = authorized_feed({**row, "is_admin": False}, after=int(batch["from_position"]), limit=FEED_LIMIT)
    return [event for event in feed["events"] if int(event["position"]) in members]


def _prompt_notes(user_id: str) -> tuple[list[str], list[dict[str, Any]]]:
    from src.repositories import personal_agent_batches_repo

    texts: list[str] = []
    deps: list[dict[str, Any]] = []
    for note in personal_agent_batches_repo().recent_notes(user_id, NOTES_IN_PROMPT):
        if deps_still_valid(user_id, note["deps"]):
            texts.append(str(note["text"]))
            deps = merge_deps(deps, note["deps"])
    return texts, deps


def _prompt_sent(user_id: str, room_chars: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    from src.repositories import personal_agent_batches_repo

    since = datetime.now(UTC) - SENT_LOOKBACK
    views: list[dict[str, Any]] = []
    deps: list[dict[str, Any]] = []
    used = len(wake_prompt.sent_block([]))
    for message in personal_agent_batches_repo().recent_messages(user_id, since, SENT_IN_PROMPT * 5):
        if len(views) >= SENT_IN_PROMPT:
            break
        if not deps_still_valid(user_id, message["deps"]):
            continue
        view = wake_prompt.sent_view(message)
        size = len(json.dumps(view, default=str)) + 8
        if used + size > room_chars:
            break
        views.append(view)
        deps = merge_deps(deps, message["deps"])
        used += size
    return views, deps


def _event_deps(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return merge_deps([{"artifact_id": str(event["artifact_id"]), "thread_ids": []} for event in events])


def _prompt_rules(user_id: str) -> list[str]:
    from src.repositories import personal_agent_rules_repo

    return [str(rule["text"]) for rule in personal_agent_rules_repo().live(user_id)]


def _standing_prompt(user_id: str, agent_id: str) -> str | None:
    from src.standing_instructions import resolver, settings

    if not settings.enabled():
        return None
    return resolver.resolve(agent_id, user_id, private_audience=True).text or ""


def _fit(events: list[dict[str, Any]], budget_chars: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    fitted: list[dict[str, Any]] = []
    used = 0
    for index, event in enumerate(events):
        size = len(json.dumps(event, default=str)) + 200
        if fitted and used + size > budget_chars:
            return fitted, events[index:]
        fitted.append(event)
        used += size
    return fitted, []


def _open_run(job_id: str, agent_id: str, user_id: str, batch_id: str) -> str:
    from src.repositories import agent_runs_repo

    run_id = f"apr_{job_id}"
    runs = agent_runs_repo()
    if runs.get(run_id) is None:
        runs.open_run(
            run_id,
            agent_id,
            user_id,
            "event",
            f"Personal agent wake {batch_id}",
            status="running",
            trigger_ref=batch_id,
            job_id=job_id,
        )
    return run_id


def _unusable(agent: dict[str, Any] | None, model: str) -> str | None:
    from app.api.broker_agent_policy import check_model_value

    if agent is None:
        return "no_agent"
    return check_model_value(model, agent, [model])


def _model_loop(
    ctx: _Context,
    *,
    agent: dict[str, Any],
    model: str,
    system: str,
    first_message: str,
    summary: RunSummary,
    deadline: float,
) -> _Stop:
    from connectors.llm.runtime import runtime_enabled
    from src.repositories import personal_agent_batches_repo

    if runtime_enabled():
        from src.personal_agent.runtime_loop import run_wake_loop

        return run_wake_loop(
            ctx,
            agent=agent,
            model=model,
            system=system,
            first_message=first_message,
            summary=summary,
            deadline=deadline,
        )
    max_calls = int(setting("max_model_calls"))
    max_tools = int(setting("max_tool_calls"))
    max_in = int(setting("max_input_tokens"))
    max_out = int(setting("max_output_tokens"))
    messages: list[dict[str, Any]] = [{"role": "user", "content": first_message}]
    batches = personal_agent_batches_repo()
    last_tools: list[str] = []
    results: list[dict[str, Any]] = []
    while summary.model_calls < max_calls:
        reason = live_reason(ctx.user_id)
        if reason is not None:
            return _Stop(Deferral(reason))
        if ctx.stop is not None:
            return _Stop(ctx.stop)
        if not batches.still_holds(ctx.batch_id, ctx.token):
            return _Stop(Deferral("claim_lost"))
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            return _Stop(None)
        try:
            client, wire_model = messages_client(model, timeout=remaining)
            bound = input_bound(client, model=wire_model, system=system, messages=messages, tools=wake_prompt.TOOLS)
            rounds = 0
            while bound > max_in and results and rounds < FIT_ROUNDS:
                rounds += 1
                messages[-1] = {"role": "user", "content": _shrunk_results(results, rounds)}
                bound = input_bound(client, model=wire_model, system=system, messages=messages, tools=wake_prompt.TOOLS)
        except Exception:
            log.warning("personal agent: model client unavailable", exc_info=True)
            summary.error = "model_error"
            return _Stop(Deferral("model_error", datetime.now(UTC) + timedelta(minutes=10)))
        if bound > max_in:
            return _Stop(None)
        attempt = spend.reserve(ctx.user_id, ctx.batch_id, model, bound, max_out)
        if attempt is None:
            moment = datetime.now(UTC)
            spend.notify_exhausted(ctx.user_id, moment)
            return _Stop(Deferral("budget", moment + BUDGET_RETRY))
        try:
            response = call_messages(
                client,
                model=wire_model,
                user_id=ctx.user_id,
                agent_id=str(agent["id"]),
                batch_id=ctx.batch_id,
                system=system,
                messages=messages,
                tools=wake_prompt.TOOLS,
                max_tokens=max_out,
            )
        except Exception:
            log.warning("personal agent: model call failed", exc_info=True)
            spend.mark_unknown(attempt)
            summary.error = "model_error"
            return _Stop(Deferral("model_error", datetime.now(UTC) + timedelta(minutes=10)))
        usage = usage_of(response)
        spend.settle(attempt, usage)
        summary.model_calls += 1
        summary.tokens_input += usage["input_tokens"]
        summary.tokens_output += usage["output_tokens"]
        summary.tokens_cache_read += usage["cache_read_input_tokens"]
        summary.tokens_cache_creation += usage["cache_creation_input_tokens"]
        summary.cost_usd += float(spend.actual_usd(model, usage))
        blocks = _block_dicts(response)
        tool_uses = [block for block in blocks if block["type"] == "tool_use"]
        if not tool_uses:
            return _Stop(None, complete=True)
        messages.append({"role": "assistant", "content": blocks})
        results = []
        last_tools = []
        for use in tool_uses:
            last_tools.append(use["name"])
            if ctx.tool_calls >= max_tools:
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": use["id"],
                        "content": _as_json({"error": "tool_budget_exhausted"}),
                    }
                )
                continue
            ctx.tool_calls += 1
            summary.tool_calls += 1
            results.append(
                {"type": "tool_result", "tool_use_id": use["id"], "content": _dispatch(ctx, use["name"], use["input"])}
            )
        messages.append({"role": "user", "content": results})
    only_intents = bool(last_tools) and all(name in wake_prompt.INTENT_TOOL_NAMES for name in last_tools)
    return _Stop(None, complete=only_intents and ctx.tool_calls < max_tools)


def run_wake(payload: dict, claim: Any) -> dict:
    from src.repositories import agents_repo, personal_agent_batches_repo, personal_agents_repo

    user_id = str(payload.get("user_id") or "")
    batch_id = str(payload.get("batch_id") or "")
    batches = personal_agent_batches_repo()
    batch = batches.take_over(batch_id, claim.lease_token, claim.job_id)
    if batch is None or str(batch["user_id"]) != user_id:
        return {"skipped": "claim_lost"}
    token = claim.lease_token
    batches.record_wake_start(user_id, batch_id)
    summary = RunSummary()
    binding = personal_agents_repo().get(user_id)
    members = [int(p) for p in batch["event_positions"]]
    everything_unfinished = {position: "unfinished" for position in members}

    reason = live_reason(user_id) if binding is not None else "paused"
    if binding is not None and reason is None:
        agent = agents_repo().get_by_id(str(binding["agent_id"]))
        model = spend.wake_model()
        reason = _unusable(agent, model)
    if reason is not None or binding is None:
        if binding is not None:
            summary.run_id = _open_run(claim.job_id, str(binding["agent_id"]), user_id, batch_id)
        outcome = finalize(
            batch_id,
            token,
            uncovered=everything_unfinished,
            deferral=Deferral(reason or "paused"),
            summary=summary,
        )
        return {"batch": batch_id, "state": outcome, "deferred": reason}

    summary.run_id = _open_run(claim.job_id, str(binding["agent_id"]), user_id, batch_id)
    batches.set_run(batch_id, token, summary.run_id)

    prior = {int(pos): str(value) for pos, value in (batch.get("dispositions") or {}).items()}
    feed_events = _load_events(user_id, batch)
    present = {int(event["position"]) for event in feed_events}
    uncovered: dict[int, str] = {}
    for position in members:
        if position not in present:
            uncovered[position] = "inaccessible"
    todo = [event for event in feed_events if prior.get(int(event["position"]), "unfinished") == "unfinished"]

    standing = _standing_prompt(user_id, str(binding["agent_id"]))
    system = wake_prompt.system_prompt([] if standing is not None else _prompt_rules(user_id), standing)
    notes, note_deps = _prompt_notes(user_id)
    overhead = len(system) + len(json.dumps(wake_prompt.TOOLS)) + sum(len(note) + 4 for note in notes) + 500
    sent, sent_deps = _prompt_sent(user_id, (int(setting("max_input_tokens")) - overhead) // 2)
    if sent:
        overhead += len(wake_prompt.sent_block(sent))
    budget_chars = int(setting("max_input_tokens")) - overhead
    fitted, overflow = _fit(todo, budget_chars)
    for event in overflow:
        uncovered[int(event["position"])] = "unfinished"
    stop = _Stop(None, complete=True)
    ctx = _Context(
        user_id=user_id,
        batch_id=batch_id,
        token=token,
        reads=OwnerReads(user_id, batch_id),
        events={str(event["event_id"]): event for event in fitted},
        context_deps=merge_deps(note_deps, sent_deps, _event_deps(fitted)),
    )
    if fitted:
        deadline = time.monotonic() + int(setting("wake_deadline_seconds"))
        stop = _model_loop(
            ctx,
            agent=agent or {},
            model=model,
            system=system,
            first_message=wake_prompt.build(notes, fitted, sent),
            summary=summary,
            deadline=deadline,
        )
    disposition = "unimportant" if stop.complete else "unfinished"
    for event in fitted:
        uncovered.setdefault(int(event["position"]), disposition)
    outcome = finalize(batch_id, token, uncovered=uncovered, deferral=stop.deferral, summary=summary)
    return {"batch": batch_id, "state": outcome, "model_calls": summary.model_calls}
