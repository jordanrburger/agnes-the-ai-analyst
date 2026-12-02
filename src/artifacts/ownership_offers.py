from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException

from src.artifacts.access_requests import _as_artifact_error, _is_person_account, _view_as_active
from src.artifacts.errors import (
    ArtifactError,
    ArtifactTrashed,
    InsufficientLevel,
    InvalidContent,
    InvalidTransferTarget,
    MessageTooLong,
    NotFound,
    QuotaExceeded,
    TransferClosed,
    TransferPending,
    UseWorkflowHandover,
)

logger = logging.getLogger(__name__)

MESSAGE_MAX = 1000
OWNER_DAILY_QUOTA = 50
LIST_LIMIT_MAX = 50

OUTCOME_ACCEPTED = "Accepted"
OUTCOME_DECLINED = "Declined"
OUTCOME_CANCELLED = "Cancelled by the owner"
_CLOSE_OUTCOME = {
    "trashed": "Artifact moved to the bin",
    "purged": "Artifact deleted",
    "deactivated": "No longer available",
    "owner_changed": "Ownership changed",
    "workflow": "No longer available",
}
_DEFAULT_CLOSE_OUTCOME = "No longer available"


@dataclass
class OfferResult:
    row: dict
    changed: bool
    previous_owner_id: str | None = None


def _utc_day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _gate() -> None:
    from app.artifacts.access import ensure_artifacts_enabled

    ensure_artifacts_enabled()


def _transfers():
    from src.repositories import artifact_ownership_transfers_repo

    return artifact_ownership_transfers_repo()


def _artifacts():
    from src.repositories import artifacts_repo

    return artifacts_repo()


def _users():
    from src.repositories import users_repo

    return users_repo()


def notice_key(transfer_id: str) -> str:
    return f"ownership_transfer:{transfer_id}:offered"


def _person_id(actor: Any) -> str:
    if not _is_person_account(actor) or _view_as_active(actor):
        raise InsufficientLevel("this action needs a signed-in person")
    return str(actor["id"])


def _clean_message(message: str | None) -> str:
    text = (message or "").strip()
    if len(text) > MESSAGE_MAX:
        raise MessageTooLong(f"the message is limited to {MESSAGE_MAX} characters")
    if "\x00" in text:
        raise InvalidContent("the message cannot contain NUL characters")
    return text


def _resolve_target(to_user_id: str | None, to_email: str | None, owner_id: str) -> dict:
    from src.service_accounts import is_person

    wanted_id = (to_user_id or "").strip()
    wanted_email = (to_email or "").strip()
    if bool(wanted_id) == bool(wanted_email):
        raise InvalidContent("name the new owner with exactly one of to_user_id or to_email")
    if "\x00" in wanted_id or "\x00" in wanted_email:
        raise InvalidTransferTarget("pick another active person on this instance")
    users = _users()
    user = users.get_by_id(wanted_id) if wanted_id else users.get_by_email_ci(wanted_email)
    if user is None or not is_person(user) or user.get("active") is False or str(user["id"]) == owner_id:
        raise InvalidTransferTarget("pick another active person on this instance")
    return user


def _lock_active_person(conn: Any, user_id: str) -> bool:
    import sqlalchemy as sa

    row = conn.execute(sa.text("SELECT active FROM users WHERE id = :u FOR SHARE"), {"u": user_id}).first()
    return row is not None and row[0] is not False


def _check_audience(pub: dict, artifacts: Any, target_id: str, owner_id: str) -> None:
    from src.artifacts.audience import audience_covers, audience_exceeded, audience_gap

    prospective = [uid for uid in artifacts.share_user_ids(pub["id"]) if uid != target_id]
    if owner_id not in prospective:
        prospective.append(owner_id)
    if not audience_covers({**pub, "owner_user_id": target_id}, grant_user_ids=prospective):
        gap = audience_gap(pub, grant_user_ids=prospective, owner_user_id=target_id)
        raise audience_exceeded(
            "the artifact's backing account does not cover everyone it would reach under the new owner",
            gap,
            first_option="pick a new owner the account covers, or remove the grants named here",
        )


def _can_read(user: Any, artifact: dict) -> bool:
    from app.artifacts.access import effective_level

    try:
        return effective_level(user, artifact) is not None
    except Exception:
        return False


def offer(
    artifact_id: str,
    actor: Any,
    *,
    to_user_id: str | None = None,
    to_email: str | None = None,
    message: str | None = "",
) -> dict:
    from src.repositories import workflows_repo

    _gate()
    owner_id = _person_id(actor)
    text = _clean_message(message)
    artifacts = _artifacts()
    transfers = _transfers()
    with artifacts.reach_lock(artifact_id):
        with artifacts.engine.begin() as conn:
            pub = artifacts.get_in(conn, artifact_id, for_update=True)
            if pub is None:
                raise NotFound("artifact not found")
            if str(pub.get("owner_user_id") or "") != owner_id:
                if _can_read(actor, pub):
                    raise InsufficientLevel("only the owner can offer an artifact to someone else")
                raise NotFound("artifact not found")
            if pub.get("status") == "trashed":
                raise ArtifactTrashed("the artifact is in the bin; restore it first")
            if workflows_repo().is_workflow(artifact_id):
                raise UseWorkflowHandover(
                    "a workflow changes hands through its own handover",
                    hint="hand it over from the workflow's page or with agnes workflow handover",
                )
            target = _resolve_target(to_user_id, to_email, owner_id)
            if transfers.pending_for_artifact(conn, artifact_id) is not None:
                raise TransferPending(
                    "this artifact already has a pending offer", hint="cancel it first, or wait for the answer"
                )
            if not _lock_active_person(conn, str(target["id"])) or not _lock_active_person(conn, owner_id):
                raise InvalidTransferTarget("pick another active person on this instance")
            _check_audience(pub, artifacts, str(target["id"]), owner_id)
            used = artifacts.bump_counter(conn, "ownership_offers", owner_id, _utc_day())
            if used > OWNER_DAILY_QUOTA:
                raise QuotaExceeded("too many ownership offers today", hint="try again tomorrow")
            created = transfers.create(
                conn, artifact_id=artifact_id, from_user_id=owner_id, to_user_id=str(target["id"]), message=text
            )
            if created is None:
                raise TransferPending(
                    "this artifact already has a pending offer", hint="cancel it first, or wait for the answer"
                )
    return created


def _load_party(transfer_id: str, actor_id: str, *, role: str) -> dict:
    row = _transfers().get(transfer_id)
    column = "to_user_id" if role == "to" else "from_user_id"
    if row is None or str(row[column]) != actor_id:
        raise NotFound("transfer not found")
    return row


def _is_replay(row: dict, status: str, actor_id: str) -> bool:
    return row["status"] == status and str(row.get("decided_by") or "") == actor_id


def get_offer(transfer_id: str, actor: Any) -> dict:
    _gate()
    actor_id = _person_id(actor)
    row = _transfers().get(transfer_id)
    if row is None or actor_id not in (str(row["from_user_id"]), str(row["to_user_id"])):
        raise NotFound("transfer not found")
    return row


def pending_for_artifact(artifact_id: str, actor: Any) -> dict | None:
    _gate()
    actor_id = _person_id(actor)
    row = _transfers().pending_for_artifact(None, artifact_id)
    if row is None or actor_id not in (str(row["from_user_id"]), str(row["to_user_id"])):
        return None
    return row


def list_pending(
    actor: Any, *, direction: str, limit: int = LIST_LIMIT_MAX, offset: int = 0
) -> tuple[list[dict], bool]:
    _gate()
    actor_id = _person_id(actor)
    bound = max(1, min(int(limit), LIST_LIMIT_MAX))
    if direction == "incoming":
        rows = _transfers().list_pending(to_user_id=actor_id, limit=bound + 1, offset=offset)
    else:
        rows = _transfers().list_pending(from_user_id=actor_id, limit=bound + 1, offset=offset)
    return rows[:bound], len(rows) > bound


def _person(user: dict | None, fallback_id: str) -> dict:
    return {
        "id": str((user or {}).get("id") or fallback_id),
        "name": (user or {}).get("name") or None,
        "email": (user or {}).get("email") or None,
    }


def present(row: dict, viewer: Any = None) -> dict:
    users = _users()
    artifact = _artifacts().get(row["artifact_id"])
    sender = users.get_by_id(row["from_user_id"])
    receiver = users.get_by_id(row["to_user_id"])
    title = (artifact or {}).get("title")
    current = _transfers().get(row["id"])
    still_pending = current is not None and current["status"] == "pending"
    if row["status"] == "pending" and not still_pending:
        row = current or row
    if not still_pending and not (artifact and viewer is not None and _can_read(viewer, artifact)):
        title = None
    return {
        "id": row["id"],
        "artifact_id": row["artifact_id"],
        "artifact_title": title,
        "from_user": _person(sender, row["from_user_id"]),
        "to_user": _person(receiver, row["to_user_id"]),
        "message": row["message"],
        "status": row["status"],
        "close_reason": row.get("close_reason"),
        "created_at": row["created_at"],
        "decided_at": row.get("decided_at"),
        "target_can_open": bool(artifact and receiver and _can_read(receiver, artifact)),
    }


def detail_for(artifact: dict, actor: Any) -> dict | None:
    if not _is_person_account(actor) or _view_as_active(actor):
        return None
    row = _transfers().pending_for_artifact(None, artifact["id"])
    if row is None or str(actor["id"]) not in (str(row["from_user_id"]), str(row["to_user_id"])):
        return None
    return present(row, actor)


def resolve_offer_notice(transfer_id: str, outcome: str, by_user_id: str | None) -> None:
    from app.notifications import resolve_notifications

    resolve_notifications(notice_key(transfer_id), outcome, by_user_id=by_user_id)
    resolve_notifications(f"ownership_transfer:{transfer_id}:blocked", outcome, by_user_id=by_user_id)


def decline(transfer_id: str, actor: Any) -> OfferResult:
    _gate()
    actor_id = _person_id(actor)
    row = _load_party(transfer_id, actor_id, role="to")
    return _close_by_party(row, to="declined", actor_id=actor_id, outcome=OUTCOME_DECLINED)


def cancel(transfer_id: str, actor: Any) -> OfferResult:
    _gate()
    actor_id = _person_id(actor)
    row = _load_party(transfer_id, actor_id, role="from")
    if row["status"] == "pending":
        artifact = _artifacts().get(row["artifact_id"])
        if artifact is None or str(artifact.get("owner_user_id") or "") != actor_id:
            fresh = _transfers().get(transfer_id)
            if fresh is None or fresh["status"] == "pending":
                raise NotFound("transfer not found")
            row = fresh
    return _close_by_party(row, to="cancelled", actor_id=actor_id, outcome=OUTCOME_CANCELLED)


def _close_by_party(row: dict, *, to: str, actor_id: str, outcome: str) -> OfferResult:
    if _is_replay(row, to, actor_id):
        return OfferResult(row, False)
    if row["status"] != "pending":
        raise TransferClosed("this offer is no longer open")
    transfers = _transfers()
    with _artifacts().engine.begin() as conn:
        won = transfers.transition(conn, row["id"], to=to, decided_by=actor_id)
    current = transfers.get(row["id"]) or row
    if not won:
        if _is_replay(current, to, actor_id):
            return OfferResult(current, False)
        raise TransferClosed("this offer is no longer open")
    resolve_offer_notice(row["id"], outcome, actor_id)
    return OfferResult(current, True)


def _invalid_reason(conn: Any, offer_row: dict, pub: dict) -> tuple[str, str] | None:
    import sqlalchemy as sa

    from src.repositories import workflows_repo
    from src.service_accounts import is_person

    if str(pub.get("owner_user_id") or "") != str(offer_row["from_user_id"]):
        return "superseded", "owner_changed"
    locked = {
        str(r[0]): r[1] is not False
        for r in conn.execute(
            sa.text("SELECT id, active FROM users WHERE id IN (:f, :t) ORDER BY id FOR SHARE"),
            {"f": offer_row["from_user_id"], "t": offer_row["to_user_id"]},
        )
    }
    if not locked.get(str(offer_row["from_user_id"])) or not locked.get(str(offer_row["to_user_id"])):
        return "cancelled", "deactivated"
    receiver = _users().get_by_id(offer_row["to_user_id"])
    if receiver is None or not is_person(receiver):
        return "cancelled", "deactivated"
    if workflows_repo().is_workflow(offer_row["artifact_id"]):
        return "cancelled", "workflow"
    return None


def accept(transfer_id: str, actor: Any) -> OfferResult:
    from src.artifacts.ownership import TransferNotApplied, transfer_ownership

    _gate()
    actor_id = _person_id(actor)
    row = _load_party(transfer_id, actor_id, role="to")
    if _is_replay(row, "accepted", actor_id):
        return OfferResult(row, False)
    if row["status"] != "pending":
        raise TransferClosed("this offer is no longer open")
    transfers = _transfers()

    def hook(conn: Any, pub: dict) -> dict:
        current = transfers.get_for_update(conn, transfer_id)
        if current is None:
            raise TransferNotApplied(("closed", None, None))
        if current["status"] != "pending":
            kind = "replay" if _is_replay(current, "accepted", actor_id) else "closed"
            raise TransferNotApplied((kind, current, None))
        invalid = _invalid_reason(conn, current, pub)
        if invalid is not None:
            to, why = invalid
            transfers.transition(conn, transfer_id, to=to, decided_by=None, close_reason=why)
            raise TransferNotApplied(("closed_now", current, why))
        if not transfers.transition(conn, transfer_id, to="accepted", decided_by=actor_id):
            raise TransferNotApplied(("closed", current, None))
        return current

    try:
        result = transfer_ownership(
            _artifacts(),
            row["artifact_id"],
            actor_id,
            precheck=lambda: None,
            check=lambda pub: None,
            previous_owner_role="manage",
            in_transaction=hook,
        )
    except HTTPException as exc:
        detail: dict[str, Any] = exc.detail if isinstance(exc.detail, dict) else {}
        code = detail.get("error")
        if exc.status_code == 409 and code == "artifact_trashed":
            raise TransferClosed("this offer is no longer open") from exc
        if exc.status_code == 409 and code == "audience_exceeded":
            _report_blocked(transfer_id)
            raise ArtifactError(
                "audience_exceeded",
                409,
                "the owner has to change who the live data reaches before you can accept",
                hint="the offer stays open; ask the owner",
            ) from exc
        if exc.status_code == 404:
            raise NotFound("transfer not found") from exc
        raise _as_artifact_error(exc) from exc
    if not result.applied:
        kind, current, why = result.hook_result
        if kind == "replay":
            return OfferResult(current, False)
        if kind == "closed_now":
            settle_closed([transfer_id], why or "", artifact_id=row["artifact_id"])
        raise TransferClosed("this offer is no longer open")
    resolve_offer_notice(transfer_id, OUTCOME_ACCEPTED, actor_id)
    return OfferResult(transfers.get(transfer_id) or row, True, result.previous_owner_id)


def _report_blocked(transfer_id: str) -> None:
    from src.artifacts import ownership_offer_notify

    ownership_offer_notify.notify_blocked(transfer_id)


def cancel_pending_in(conn: Any, artifact_id: str, reason: str) -> list[str]:
    from src.repositories import RequiresPostgresBackend

    try:
        return _transfers().cancel_pending_for_artifact_in(conn, artifact_id, reason)
    except RequiresPostgresBackend:
        return []


def pending_ids(artifact_id: str) -> list[str]:
    from src.repositories import RequiresPostgresBackend

    try:
        return _transfers().pending_ids_for_artifact(artifact_id)
    except RequiresPostgresBackend:
        return []
    except Exception:
        logger.warning("ownership-offers: could not list pending offers for %s", artifact_id, exc_info=True)
        return []


def settle_closed(transfer_ids: list[str], reason: str, *, artifact_id: str | None = None) -> None:
    from src.audit_helpers import log_safe

    outcome = _CLOSE_OUTCOME.get(reason, _DEFAULT_CLOSE_OUTCOME)
    for transfer_id in transfer_ids:
        try:
            resource = artifact_id
            if resource is None:
                row = _transfers().get(transfer_id)
                resource = row["artifact_id"] if row else None
            resolve_offer_notice(transfer_id, outcome, None)
            log_safe(
                user_id=None,
                action="artifact.ownership.offer_close",
                resource=resource,
                params={"transfer_id": transfer_id, "close_reason": reason},
            )
        except Exception:
            logger.warning("ownership-offers: could not settle closed offer %s", transfer_id, exc_info=True)


def cancel_for_user(user_id: str, reason: str) -> list[str]:
    from src.repositories import RequiresPostgresBackend

    try:
        with _artifacts().engine.begin() as conn:
            ids = _transfers().cancel_pending_for_user_in(conn, user_id, reason)
    except RequiresPostgresBackend:
        return []
    settle_closed(ids, reason)
    return ids


def pending_ids_for_user(user_id: str) -> list[str]:
    from src.repositories import RequiresPostgresBackend

    try:
        transfers = _transfers()
    except RequiresPostgresBackend:
        return []
    ids: list[str] = []
    for column in ("to_user_id", "from_user_id"):
        offset = 0
        while True:
            rows = transfers.list_pending(**{column: user_id}, limit=200, offset=offset)
            ids += [row["id"] for row in rows]
            if len(rows) < 200:
                break
            offset += 200
    return list(dict.fromkeys(ids))


def resolve_notices_of_deleted(transfer_ids: list[str]) -> None:
    for transfer_id in transfer_ids:
        resolve_offer_notice(transfer_id, _DEFAULT_CLOSE_OUTCOME, None)
