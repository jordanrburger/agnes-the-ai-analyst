from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from connectors.llm.exceptions import TRANSIENT_LLM_ERRORS
from src.issue_privacy import withheld_from_sinks
from src.issue_triage import (
    MOVE_FAILED,
    MOVE_TRIAGE,
    REASON_CLASSIFIER_FAILED,
    REASON_RESPONDER_GONE,
    REASON_WITHHELD,
    Decision,
    classify,
    default_responder,
    load_rubric,
    resolve_responder,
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
    confidence, move = None, MOVE_TRIAGE
    if withheld_from_sinks(report):
        state, responder, reason = "skipped", default_responder(rubric), REASON_WITHHELD
    else:
        try:
            decision = classify(report, rubric)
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
    assigned = triage.assign(
        issue_id,
        state=state,
        responder=responder,
        confidence=confidence,
        reason=reason,
        actor_id=None,
        move=move,
        from_states=("waiting",),
    )
    if not assigned:
        return {"skipped": "not_waiting"}
    if responder.kind == "support_tracker":
        _deliver(issue_id)
    else:
        from app.services.issue_responders import announce_assignment

        announce_assignment(report, responder, assigned)
    return {"state": state, "responder_id": responder.id}


STALE_SECONDS = 600


def sweep(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        requeued = issue_triage_repo().requeue_stale_waiting(older_than_seconds=STALE_SECONDS)
        from app.services.issue_responders import close_all_if_off

        close_all_if_off()
        return {"requeued": requeued}
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
