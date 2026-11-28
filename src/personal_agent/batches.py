from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from src.personal_agent.settings import feature_enabled, setting

log = logging.getLogger(__name__)

WAKE_JOB_KIND = "personal-agent-wake"
SWEEP_JOB_KIND = "personal-agent-sweep"
IMMEDIATE_KINDS = frozenset({"mention", "share"})
FEED_LIMIT = 500
SWEEP_BATCH_LIMIT = 100
PROVISION_SWEEP_LIMIT = 50
STRANDED_AFTER = timedelta(minutes=5)
STRANDED_RETRY = timedelta(minutes=15)
BUDGET_RETRY = timedelta(minutes=15)
TERMINAL_DISPOSITIONS = frozenset({"messaged", "digest", "unimportant", "inaccessible"})
MAX_UNDECIDED_WAKES = 2


@dataclass
class Deferral:
    reason: str
    retry_at: datetime | None = None


@dataclass
class RunSummary:
    run_id: str | None = None
    tokens_input: int = 0
    tokens_output: int = 0
    tokens_cache_read: int = 0
    tokens_cache_creation: int = 0
    cost_usd: float = 0.0
    model_calls: int = 0
    tool_calls: int = 0
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def day_start(now: datetime) -> datetime:
    return datetime(now.year, now.month, now.day, tzinfo=UTC)


def _judged(user_id: str) -> dict[str, Any] | None:
    from src.repositories import users_repo

    row = users_repo().get_by_id(user_id)
    if row is None or row.get("active") is False:
        return None
    return {**row, "is_admin": False}


def _covered(intent: dict[str, Any]) -> list[int]:
    return [int(p) for p in (intent["payload"].get("event_positions") or [])]


def _overlapping_messages(
    intents: list[dict[str, Any]], dispositions: dict[int, str], members: set[int]
) -> list[dict[str, Any]]:
    messaged = {position for position, value in dispositions.items() if value == "messaged"}
    overlapping: list[dict[str, Any]] = []
    for intent in intents:
        if intent["kind"] != "message":
            continue
        positions = {position for position in _covered(intent) if position in members}
        if positions & messaged:
            overlapping.append(intent)
        else:
            messaged |= positions
    return overlapping


def live_reason(user_id: str) -> str | None:
    from src.personal_agent.owner_reads import OwnerReadError, _live_owner

    try:
        _live_owner(user_id)
    except OwnerReadError as exc:
        return exc.code
    return None


def finalize(
    batch_id: str,
    token: str,
    *,
    uncovered: dict[int, str],
    deferral: Deferral | None,
    summary: RunSummary,
    now: datetime | None = None,
) -> str:
    from src.personal_agent.notices import hasten_on
    from src.personal_agent.owner_reads import deps_still_valid
    from src.repositories import personal_agent_batches_repo, personal_agent_digests_repo
    from src.repositories.agent_runs_pg import close_run_on

    moment = now or datetime.now(UTC)
    repo = personal_agent_batches_repo()
    batch = repo.get(batch_id)
    if batch is None:
        return "missing"
    user_id = str(batch["user_id"])
    intents = repo.list_intents(batch_id, ("staged",))
    final: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    inactive = live_reason(user_id)
    for intent in intents:
        keep = inactive is None and deps_still_valid(user_id, intent["deps"])
        (final if keep else dropped).append(intent)
    if inactive is not None and deferral is None:
        deferral = Deferral(inactive)

    prior = {int(pos): str(value) for pos, value in (batch.get("dispositions") or {}).items()}
    dispositions: dict[int, str] = {}
    members = [int(p) for p in batch["event_positions"]]
    for position in members:
        if prior.get(position) in TERMINAL_DISPOSITIONS:
            dispositions[position] = prior[position]
    overlapping = _overlapping_messages(final, dispositions, set(members))
    overlapping_ids = {intent["id"] for intent in overlapping}
    final = [intent for intent in final if intent["id"] not in overlapping_ids]
    dropped = dropped + overlapping
    for intent in sorted(final, key=lambda i: i["kind"] != "message"):
        if intent["kind"] not in ("message", "digest"):
            continue
        for position in _covered(intent):
            if position in members and position not in dispositions:
                dispositions[position] = "messaged" if intent["kind"] == "message" else "digest"
    for intent in dropped:
        if inactive is not None or intent["kind"] not in ("message", "digest") or intent["id"] in overlapping_ids:
            continue
        for position in _covered(intent):
            if position in members and position not in dispositions:
                dispositions[position] = "inaccessible"
    for intent in overlapping:
        for position in _covered(intent):
            if position in members and position not in dispositions:
                dispositions[position] = "unfinished"
    for position in members:
        dispositions.setdefault(position, uncovered.get(position, "unfinished"))

    unfinished = [p for p, value in dispositions.items() if value == "unfinished"]
    undecided_wakes = int(batch.get("undecided_wakes") or 0)
    open_before = sum(1 for position in members if prior.get(position) not in TERMINAL_DISPOSITIONS)
    if len(unfinished) < open_before:
        undecided_wakes = 0
    elif unfinished and deferral is None:
        undecided_wakes += 1
    not_judged: list[int] = []
    if unfinished and deferral is None and undecided_wakes >= MAX_UNDECIDED_WAKES:
        not_judged = unfinished
        for position in unfinished:
            dispositions[position] = "unimportant"
        unfinished = []
        log.warning(
            "personal agent: batch %s recorded %d events unimportant without a decision", batch_id, len(not_judged)
        )
    state = "deferred" if unfinished else "done"
    effective = deferral or Deferral("caps", moment + timedelta(minutes=int(setting("batch_window_minutes"))))
    run_status = "failed" if summary.error else "succeeded"

    with repo.engine.begin() as conn:
        if not repo.holds(conn, batch_id, token):
            return "claim_lost"
        repo.set_intent_state(conn, [i["id"] for i in final], "final")
        repo.set_intent_state(conn, [i["id"] for i in dropped], "dropped")
        for intent in final:
            payload = intent["payload"]
            if intent["kind"] == "message":
                repo.insert_outbox(
                    conn,
                    outbox_id=f"pao_{uuid4().hex}",
                    user_id=user_id,
                    intent_id=intent["id"],
                    text=str(payload.get("text") or ""),
                    url=payload.get("url"),
                    importance="high" if payload.get("importance") == "high" else "normal",
                )
            elif intent["kind"] == "digest":
                repo.insert_digest_item(
                    conn,
                    item_id=f"pad_{uuid4().hex}",
                    user_id=user_id,
                    intent_id=intent["id"],
                    artifact_id=str(payload.get("artifact_id") or ""),
                    event_id=payload.get("event_id"),
                    summary=str(payload.get("summary") or ""),
                    deps=intent["deps"],
                )
            elif intent["kind"] == "note":
                repo.insert_note(
                    conn,
                    note_id=f"pan_{uuid4().hex}",
                    user_id=user_id,
                    intent_id=intent["id"],
                    text=str(payload.get("text") or ""),
                    deps=intent["deps"],
                )
        personal_agent_digests_repo().record_dispositions(conn, user_id, batch_id, dispositions)
        hasten_on(conn, user_id, [p for p, value in dispositions.items() if value != "messaged"], moment)
        counts: dict[str, int] = {}
        for value in dispositions.values():
            counts[value] = counts.get(value, 0) + 1
        if summary.run_id:
            close_run_on(
                conn,
                summary.run_id,
                run_status,
                summary=f"{len(members)} events: "
                + ", ".join(f"{n} {k}" for k, n in sorted(counts.items()))
                + (f" ({len(not_judged)} not judged after {MAX_UNDECIDED_WAKES} wakes)" if not_judged else ""),
                outcome={
                    "batch_id": batch_id,
                    "dispositions": counts,
                    "deferred": effective.reason if unfinished else None,
                    "model_calls": summary.model_calls,
                    "tool_calls": summary.tool_calls,
                    "not_judged": len(not_judged),
                },
                error_code=summary.error,
                tokens_input=summary.tokens_input,
                tokens_output=summary.tokens_output,
                tokens_cache_read=summary.tokens_cache_read,
                tokens_cache_creation=summary.tokens_cache_creation,
                cost_usd=summary.cost_usd,
            )
        repo.finish(
            conn,
            batch_id,
            state=state,
            dispositions={str(p): v for p, v in sorted(dispositions.items())},
            retry_at=effective.retry_at if unfinished else None,
            defer_reason=effective.reason if unfinished else None,
            now=moment,
            undecided_wakes=undecided_wakes,
        )
        if not unfinished:
            repo.advance_checkpoint(conn, user_id, int(batch["to_position"]))
    return state


def enqueue_wake(batch: dict[str, Any]) -> str | None:
    from src.repositories import jobs_repo, personal_agent_batches_repo

    job = jobs_repo().enqueue(
        WAKE_JOB_KIND,
        {"user_id": batch["user_id"], "batch_id": batch["id"]},
        idempotency_key=f"{WAKE_JOB_KIND}:{batch['id']}",
    )
    job_id = str(job["id"]) if job else None
    if job_id:
        personal_agent_batches_repo().set_job(batch["id"], job_id)
    return job_id


def _under_daily_cap(user_id: str, now: datetime) -> bool:
    from src.repositories import personal_agent_batches_repo

    started = personal_agent_batches_repo().wake_starts_since(user_id, day_start(now))
    return started < int(setting("max_wakes_per_day"))


def _wake_allowed(user_id: str, now: datetime) -> bool:
    from src.repositories import personal_agent_batches_repo

    if personal_agent_batches_repo().in_flight_count() >= int(setting("instance_concurrency")):
        return False
    return _under_daily_cap(user_id, now)


def _claim_for(user_id: str, checkpoint: int, now: datetime) -> bool:
    from src.artifacts.feed import authorized_feed
    from src.personal_agent import spend
    from src.personal_agent.notices import agent_events
    from src.repositories import personal_agent_batches_repo

    repo = personal_agent_batches_repo()
    if repo.open_for_user(user_id) is not None:
        return False
    judged = _judged(user_id)
    if judged is None:
        return False
    feed = authorized_feed(judged, after=checkpoint, limit=FEED_LIMIT)
    events = agent_events(user_id, feed["events"])
    if not events:
        if int(feed["next_after"]) > checkpoint:
            repo.advance_checkpoint_direct(user_id, int(feed["next_after"]))
        return False
    window = timedelta(minutes=int(setting("batch_window_minutes")))
    urgent = any(event["kind"] in IMMEDIATE_KINDS for event in events)
    oldest = min(event["created_at"] for event in events)
    if not urgent and oldest > now - window:
        return False
    if not _wake_allowed(user_id, now):
        return False
    batch_id = f"pab_{uuid4().hex}"
    admitted = spend.admits(user_id)
    if not repo.claim(
        batch_id,
        user_id,
        checkpoint,
        int(feed["next_after"]),
        [int(event["position"]) for event in events],
        retry_at=None if admitted else now + BUDGET_RETRY,
        defer_reason=None if admitted else "budget",
    ):
        return False
    if not admitted:
        spend.notify_exhausted(user_id, now)
        return False
    claimed = repo.get(batch_id)
    if claimed is not None:
        enqueue_wake(claimed)
    return True


def _provision_missing(now: datetime) -> None:
    from src.personal_agent.audience import audience_filter
    from src.personal_agent.provisioning import enqueue_provision, repair_instructions
    from src.repositories import artifact_follows_repo

    repair_instructions()
    try:
        rule = audience_filter()
        enqueue_provision(
            artifact_follows_repo().users_missing_personal_agent(
                now=now,
                limit=PROVISION_SWEEP_LIMIT,
                include_groups=rule.include,
                exclude_groups=rule.exclude,
                include_wins=rule.include_wins,
            )
        )
    except Exception:
        log.warning("personal agent: could not find people missing an agent", exc_info=True)


def sweep(now: datetime | None = None) -> int:
    from src.personal_agent import spend
    from src.personal_agent.notices import run_fallback
    from src.repositories import personal_agent_batches_repo, personal_agents_repo

    moment = now or datetime.now(UTC)
    try:
        run_fallback(moment)
    except Exception:
        log.warning("personal agent: fallback notices failed", exc_info=True)
    if not feature_enabled():
        return 0
    spend.sweep_stale_reservations(moment)
    repo = personal_agent_batches_repo()
    repo.clamp_retry("budget", moment + BUDGET_RETRY)
    started = 0
    for batch in repo.stranded(moment - STRANDED_AFTER, SWEEP_BATCH_LIMIT):
        repo.defer(batch["id"], retry_at=moment + STRANDED_RETRY, reason="wake_failed")
    for batch in repo.deferred_ready(moment, SWEEP_BATCH_LIMIT):
        owner = str(batch["user_id"])
        if live_reason(owner) is not None:
            continue
        if not _under_daily_cap(owner, moment):
            continue
        if repo.in_flight_count() >= int(setting("instance_concurrency")):
            break
        if not spend.admits(owner):
            if repo.postpone(batch["id"], retry_at=moment + BUDGET_RETRY, reason="budget"):
                spend.notify_exhausted(owner, moment)
            continue
        if repo.reopen(batch["id"]):
            enqueue_wake(batch)
            started += 1
    _provision_missing(moment)
    bindings = personal_agents_repo()
    for user_id in bindings.list_active_user_ids():
        binding = bindings.get(user_id)
        if binding is None or live_reason(user_id) is not None:
            continue
        try:
            if _claim_for(user_id, int(binding["checkpoint_position"]), moment):
                started += 1
        except Exception:
            log.warning("personal agent: sweep failed for one person", exc_info=True)
    from src.personal_agent.delivery import enqueue_pending
    from src.personal_agent.digest import enqueue_due

    try:
        enqueue_due(moment)
    except Exception:
        log.warning("personal agent: digest scheduling failed", exc_info=True)
    enqueue_pending()
    return started


def run_sweep_job(payload: dict) -> dict:
    return {"started": sweep()}
