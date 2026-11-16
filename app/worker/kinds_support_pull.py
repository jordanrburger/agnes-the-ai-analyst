from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from app import support_config
from src.repository_errors import RequiresPostgresBackend
from src.wallet.storable import storable_text

logger = logging.getLogger(__name__)

_BUDGET_FRACTION = 0.6
_MAX_POLLS_PER_TICK = 20
_MAX_CURSOR = 4096
_MAX_KEY = 128
_ATTACHMENT_FETCHES = 3
_LAG_GRACE = timedelta(minutes=2)


def _request(state: dict[str, Any]) -> dict[str, Any] | str:
    from app.services.support_sender import CONTRACT_VERSION

    body: dict[str, Any] = {"contract_version": CONTRACT_VERSION, "op": "changes"}
    if state["cursor"]:
        body["cursor"] = state["cursor"]
    else:
        cutover = support_config.cutover_at()
        if cutover is None:
            return "no_cutover"
        if cutover > datetime.now(UTC):
            return "cutover_ahead"
        body["since"] = cutover.isoformat()
    if state["results"] is not None:
        body["results"] = state["results"]
    return body


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _answer(raw: dict[str, Any]) -> tuple[str, datetime | None, bool, list[Any]] | None:
    cursor, more, changes = raw.get("next_cursor"), raw.get("more"), raw.get("changes")
    if raw.get("ok") is not True or not isinstance(more, bool) or not isinstance(changes, list):
        return None
    if not isinstance(cursor, str) or not cursor or len(cursor) > _MAX_CURSOR or storable_text(cursor) != cursor:
        return None
    return cursor, _timestamp(raw.get("cursor_at")), more, changes


def _issue_keys(changes: list[Any]) -> list[str] | None:
    keys: list[str] = []
    for change in changes:
        key = change.get("issue_key") if isinstance(change, dict) else None
        if not isinstance(key, str) or not key.strip() or len(key) > _MAX_KEY or storable_text(key) != key:
            return None
        keys.append(key.strip())
    return keys


def _results(keys: list[str], body: dict[str, Any]) -> dict[str, Any]:
    return {**body, "issue_keys": keys, "skipped_participants": body.get("skipped_participants", [])}


def _log_lag(applied: list[dict[str, Any]], previous_cursor_at: datetime | None) -> None:
    if previous_cursor_at is None:
        return
    bound = previous_cursor_at - _LAG_GRACE
    for change in applied:
        if change["updated_at"] < bound:
            logger.info(
                "support pull lag: %s (%s) updated %ds before the previous answer's cursor_at; only the "
                "look-back found it",
                change["issue_key"] or "-",
                change["issue_id"],
                int((previous_cursor_at - change["updated_at"]).total_seconds()),
            )


def _readable(failure: str | None) -> str:
    if failure is None:
        return "Nothing was sent: check the support tracker's intake address and the intake secret."
    if failure.startswith(("401", "403")):
        return "The support tracker refused the intake secret."
    if failure.endswith(" busy"):
        return "Another pull for this instance was still running. The next pull is at the usual interval."
    if failure == "tracker unreachable":
        return "The support tracker could not be reached."
    return "The support tracker could not answer. The server log has the details."


_APPLY_ERRORS = {
    "apply_conflict": "Two changes to one report collided. They are applied again at the next pull.",
    "unsupported_version": "The support tracker sent changes in a format this instance does not read.",
}


def _run_followups(followups: list[Any]) -> None:
    for task in followups:
        try:
            task()
        except Exception:
            logger.exception("support pull: a follow-up after applying changes failed")


def run_support_pull(_payload: dict) -> dict[str, Any]:
    if not support_config.inbound_pulls():
        return {"skipped": "push_mode"}
    if not support_config.outbound_can_reach_tracker():
        return {"skipped": "not_configured"}

    from app.api.support import apply_support_changes
    from app.services.support_sender import SendResult, fetch_pending_attachments, post_changes
    from src.repositories import support_pull_state_repo

    try:
        repo = support_pull_state_repo()
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}

    deadline = time.monotonic() + max(1.0, support_config.pull_interval_seconds() * _BUDGET_FRACTION)
    summary: dict[str, Any] = {"polls": 0, "changes": 0, "applied": 0, "attachments_added": 0, "more": False}
    state = repo.get()
    while True:
        request = _request(state)
        if isinstance(request, str):
            if request == "no_cutover":
                repo.record_error("No date is set under Mirror reports filed after, so there is nothing to pull.")
            summary["skipped"] = request
            break

        summary["polls"] += 1
        raw = post_changes(request)
        if isinstance(raw, SendResult):
            summary["error"] = raw.failure or "not sent"
            repo.record_error(_readable(raw.failure))
            break
        answer = _answer(raw)
        if answer is None:
            summary["error"] = "invalid_answer"
            repo.record_error("The support tracker's answer could not be read.")
            break
        next_cursor, cursor_at, more, changes = answer
        keys = _issue_keys(changes)
        if keys is None:
            summary["error"] = "invalid_issue_key"
            repo.record_error("The support tracker sent a change without a usable ticket key, so nothing was applied.")
            break

        try:
            outcome = apply_support_changes({**raw, "per_change_results": True}, fetch_attachments=False)
        except Exception:
            repo.record_error("Applying the support tracker's changes failed. The server log has the details.")
            raise
        summary["changes"] += len(changes)
        summary["applied"] += outcome.body.get("applied", 0)
        summary["attachments_added"] += outcome.body.get("attachments_added", 0)
        _run_followups(outcome.followups)
        if outcome.status != 200:
            summary["error"] = outcome.body.get("error")
            repo.record_error(
                _APPLY_ERRORS.get(str(summary["error"]), "The support tracker sent changes this instance cannot read.")
            )
            break

        _log_lag(outcome.applied, state["cursor_at"])
        results = _results(keys, outcome.body) if changes else None
        if not repo.store_answer(previous=state["cursor"], cursor=next_cursor, cursor_at=cursor_at, results=results):
            summary["error"] = "cursor_moved"
            logger.info("support pull: another pull moved the cursor first; this answer's cursor is not stored")
            break
        state = {**state, "cursor": next_cursor, "cursor_at": cursor_at, "results": results}

        if not more:
            break
        if summary["polls"] >= _MAX_POLLS_PER_TICK or time.monotonic() >= deadline:
            summary["more"] = True
            break

    if summary["attachments_added"]:
        fetch_pending_attachments(
            limit=min(summary["attachments_added"], _ATTACHMENT_FETCHES), deadline=deadline, first_row_always=False
        )
    return summary
