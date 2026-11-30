from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from connectors.llm.exceptions import TRANSIENT_LLM_ERRORS
from src.issue_answer_hold import SWEEP_GRACE_SECONDS, SWEEP_LIMIT, holds
from src.issue_triage import (
    MOVE_FAILED,
    MOVE_TRIAGE,
    REASON_CLASSIFIER_FAILED,
    REASON_REPORTER_ALONE,
    REASON_RESPONDER_GONE,
    Decision,
    Responder,
    classify,
    default_responder,
    load_rubric,
    resolve_responder,
    restricted_reason,
    triage_on,
)
from src.models.issue_triage import DEFAULT_RESPONDER_ID, TRIAGE_JOB_KIND, TRIAGE_RETRY_IN_SECONDS
from src.repositories import RequiresPostgresBackend, issue_reports_repo, issue_triage_repo

logger = logging.getLogger(__name__)


def _deliver(issue_id: str) -> None:
    from app.services.support_sender import deliver_report

    deliver_report(issue_id)


def _retry_window_s() -> int:
    from app.worker.registry import job_max_attempts

    return TRIAGE_RETRY_IN_SECONDS * (job_max_attempts(TRIAGE_JOB_KIND) - 1)


def run(payload: dict[str, Any]) -> dict[str, Any]:
    issue_id = str(payload.get("issue_id") or "")
    if not issue_id:
        return {"skipped": "no_issue_id"}
    try:
        triage = issue_triage_repo()
        report = issue_reports_repo().get(issue_id)
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
    current = triage.get(issue_id)
    if report is None or current is None or current["state"] != "waiting":
        return {"skipped": "not_waiting"}
    rubric = load_rubric()
    if not (triage_on() and rubric.enabled):
        if not triage.release_waiting(issue_id):
            return {"skipped": "not_waiting"}
        _deliver(issue_id)
        return {"released": "triage_off"}
    from app.services.issue_responders import past_reporter, tracker_refusal

    confidence, move = None, MOVE_TRIAGE
    restricted = restricted_reason(report)
    if restricted is not None:
        state, responder, reason = "skipped", default_responder(rubric), restricted
    else:
        try:
            offer_tracker = (
                all(r.kind != "support_tracker" for r in rubric.responders) or tracker_refusal(report) is None
            )
            decision = classify(report, rubric, offer_tracker=offer_tracker)
            state = "decided"
        except Exception as exc:
            if (
                isinstance(exc, TRANSIENT_LLM_ERRORS)
                and (datetime.now(UTC) - current["set_at"]).total_seconds() < _retry_window_s()
            ):
                raise
            logger.exception("issue triage: the decision failed for %s; it goes to the default responder", issue_id)
            decision = Decision(
                responder_id=DEFAULT_RESPONDER_ID,
                confidence=None,
                reason=f"{REASON_CLASSIFIER_FAILED}: {type(exc).__name__}",
                move=MOVE_FAILED,
            )
            state = "failed"
        responder = resolve_responder(rubric, decision.responder_id)
        reason = (
            decision.reason
            if responder.id == decision.responder_id
            else f"{REASON_RESPONDER_GONE}: picked `{decision.responder_id}`: {decision.reason}"
        )
        confidence, move = decision.confidence, decision.move
    redirect = past_reporter(rubric, responder, report)
    assigned = triage.assign(
        issue_id,
        state=state,
        responder=responder,
        confidence=confidence,
        reason=reason,
        actor_id=None,
        move=move,
        from_states=("waiting",),
        hold=holds(report, state=state, sensitive=responder.sensitive),
        unheld=None if redirect is None else (redirect, f"{REASON_REPORTER_ALONE}: picked `{responder.id}`: {reason}"),
    )
    if not assigned:
        return {"skipped": "not_waiting"}
    if assigned.held:
        _refresh_admin_queue()
        return {"state": state, "responder_id": responder.id, "held": True}
    responder = redirect or responder
    _route(report, responder, assigned.version)
    return {"state": state, "responder_id": responder.id}


def _refresh_admin_queue() -> None:
    from app.services.admin_queue_notify import refresh_waiting_counts

    refresh_waiting_counts()


def _route(report: dict[str, Any], responder: Responder, version: int) -> None:
    if responder.kind == "support_tracker":
        _deliver(str(report["id"]))
    else:
        from app.services.issue_responders import announce_assignment

        announce_assignment(report, responder, version)


def route(payload: dict[str, Any]) -> dict[str, Any]:
    issue_id = str(payload.get("issue_id") or "")
    if not issue_id:
        return {"skipped": "no_issue_id"}
    try:
        triage = issue_triage_repo().get(issue_id)
        report = issue_reports_repo().get(issue_id)
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
    if report is None or triage is None or triage["responder_id"] is None:
        return {"skipped": "not_triaged"}
    routed = triage["responder_id"]
    if triage["responder_kind"] == "support_tracker":
        _deliver(issue_id)
    else:
        responder = resolve_responder(load_rubric(), routed)
        _route(report, responder, int(triage["version"]))
        routed = responder.id
    _refresh_admin_queue()
    return {"routed": routed}


def time_out(payload: dict[str, Any]) -> dict[str, Any]:
    issue_id = str(payload.get("issue_id") or "")
    if not issue_id:
        return {"skipped": "no_issue_id"}
    try:
        return {"timed_out": issue_triage_repo().time_out_hold(issue_id)}
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}


STALE_SECONDS = 600


def _resolve_unanswered(issue_ids: list[str]) -> int:
    from app.services.issue_reply_notify import notify_resolved

    reports, resolved = issue_reports_repo(), 0
    for issue_id in issue_ids:
        done = reports.resolve_unanswered(issue_id)
        if done is None:
            continue
        resolved += 1
        try:
            notify_resolved(done, actor_id=None)
        except Exception:
            logger.warning("issue %s: resolved after no reply, but its notifications failed", issue_id, exc_info=True)
    return resolved


def sweep(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        repo = issue_triage_repo()
        requeued = repo.requeue_stale_waiting(older_than_seconds=STALE_SECONDS)
        timed_out = sum(
            repo.time_out_hold(issue_id)
            for issue_id in repo.overdue_holds(grace_seconds=SWEEP_GRACE_SECONDS, limit=SWEEP_LIMIT)
        )
        resolved = _resolve_unanswered(repo.overdue_answered(limit=SWEEP_LIMIT))
        from app.services.issue_responders import reconcile_items

        reconcile_items()
        return {"requeued": requeued, "timed_out": timed_out, "resolved": resolved}
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
