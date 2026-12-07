from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException

from src.data_apps.identity import data_identity_of, service_account_of
from src.data_apps.ownership_transfer import STOPPED_NOTE, owner_data_access_warning, transfer_owner

logger = logging.getLogger(__name__)

MESSAGE_MAX = 1000
OWNER_DAILY_QUOTA = 50
CLAIM_PREFIX = "in_progress:"
CLAIM_STALE_AFTER = timedelta(minutes=10)
LIST_LIMIT_MAX = 50

OUTCOME_ACCEPTED = "Accepted"
OUTCOME_DECLINED = "Declined"
OUTCOME_CANCELLED = "Cancelled by the owner"
_CLOSE_OUTCOME = {
    "trashed": "App moved to the bin",
    "purged": "App deleted",
    "deactivated": "No longer available",
    "owner_changed": "Ownership changed",
}
_DEFAULT_CLOSE_OUTCOME = "No longer available"

KIND_OFFER = "data_app_ownership_offer"
KIND_ANSWERED = "data_app_ownership_answered"
TARGET_TYPE = "data_app_ownership_offer"


class OfferError(Exception):
    def __init__(
        self, code: str, status: int, message: str, hint: str | None = None, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.hint = hint
        self.extra = dict(extra or {})

    def as_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {**self.extra, "error": self.code, "message": self.message}
        if self.hint:
            body["hint"] = self.hint
        return body


def _not_found() -> OfferError:
    return OfferError("not_found", 404, "offer not found")


def _closed() -> OfferError:
    return OfferError("transfer_closed", 409, "this offer is no longer open")


@dataclass
class OfferResult:
    row: dict
    changed: bool
    redeploy_required: bool | None = None
    redeployed: bool | None = None
    new_owner_can_deploy: bool | None = None
    notes: list[str] = field(default_factory=list)


def _offers():
    from src.repositories import data_app_ownership_offers_repo

    return data_app_ownership_offers_repo()


def _apps():
    from src.repositories import data_apps_repo

    return data_apps_repo()


def _users():
    from src.repositories import users_repo

    return users_repo()


def offer_notice_key(offer_id: str) -> str:
    return f"data_app_ownership_offer:{offer_id}:offered"


def _utc_day_start() -> datetime:
    return datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def _clean_message(message: str | None) -> str:
    text = (message or "").strip()
    if len(text) > MESSAGE_MAX:
        raise OfferError("message_too_long", 422, f"the message is limited to {MESSAGE_MAX} characters")
    if "\x00" in text:
        raise OfferError("invalid_content", 422, "the message cannot contain NUL characters")
    return text


def _invalid_target() -> OfferError:
    return OfferError("invalid_transfer_target", 422, "pick another active person on this instance")


def _resolve_target(to_user_id: str | None, to_email: str | None, owner_id: str) -> dict:
    from src.service_accounts import is_person

    wanted_id = (to_user_id or "").strip()
    wanted_email = (to_email or "").strip()
    if bool(wanted_id) == bool(wanted_email):
        raise OfferError("invalid_content", 422, "name the new owner with exactly one of to_user_id or to_email")
    if "\x00" in wanted_id or "\x00" in wanted_email:
        raise _invalid_target()
    users = _users()
    user = users.get_by_id(wanted_id) if wanted_id else users.get_by_email_ci(wanted_email)
    if user is None or not is_person(user) or user.get("active") is False or str(user["id"]) == owner_id:
        raise _invalid_target()
    return user


def _lock_active_person(conn: Any, user_id: str) -> bool:
    import sqlalchemy as sa

    row = conn.execute(sa.text("SELECT active FROM users WHERE id = :u FOR SHARE"), {"u": user_id}).first()
    return row is not None and row[0] is not False


def offer(
    row: dict,
    actor_id: str,
    *,
    to_user_id: str | None = None,
    to_email: str | None = None,
    message: str | None = "",
    keep_as_collaborator: bool = True,
    confirm_owner_data_access: bool = False,
) -> dict:
    import sqlalchemy as sa

    if str(row.get("owner_user_id") or "") != actor_id:
        raise OfferError("only_owner_can_offer", 403, "only the owner can offer an app to someone else")
    if row.get("repo_mode") == "linked":
        raise OfferError("linked_app_has_no_owner_to_transfer", 400, "a linked app has no owner to hand over")
    if row.get("is_draft"):
        raise OfferError("use_parent_app_slug", 400, "offer the app itself, its drafts move with it")
    if row.get("trashed_at") is not None:
        raise OfferError("data_app_trashed", 409, "the app is in the bin; restore it first")
    text = _clean_message(message)
    target = _resolve_target(to_user_id, to_email, actor_id)
    owner_mode = data_identity_of(row) == "owner"
    if owner_mode and not confirm_owner_data_access:
        raise OfferError(
            "transfer_needs_confirmation",
            409,
            owner_data_access_warning(str(target.get("email") or target["id"])),
        )
    offers = _offers()
    pending_error = OfferError(
        "transfer_pending", 409, "this app already has a pending offer", hint="cancel it first, or wait for the answer"
    )
    with offers.engine.begin() as conn:
        locked = conn.execute(
            sa.text("SELECT owner_user_id, trashed_at FROM data_apps WHERE id = :id FOR UPDATE"), {"id": row["id"]}
        ).first()
        if locked is None:
            raise OfferError("not_found", 404, "app not found")
        if str(locked[0]) != actor_id:
            raise OfferError("only_owner_can_offer", 403, "only the owner can offer an app to someone else")
        if locked[1] is not None:
            raise OfferError("data_app_trashed", 409, "the app is in the bin; restore it first")
        if offers.pending_for_app(conn, row["id"]) is not None:
            raise pending_error
        if not _lock_active_person(conn, str(target["id"])) or not _lock_active_person(conn, actor_id):
            raise _invalid_target()
        if offers.count_created_since(conn, actor_id, _utc_day_start()) >= OWNER_DAILY_QUOTA:
            raise OfferError("quota_exceeded", 429, "too many ownership offers today", hint="try again tomorrow")
        created = offers.create(
            conn,
            app_id=row["id"],
            from_user_id=actor_id,
            to_user_id=str(target["id"]),
            message=text,
            owner_data_access_confirmed=bool(owner_mode and confirm_owner_data_access),
            keep_as_collaborator=bool(keep_as_collaborator),
        )
        if created is None:
            raise pending_error
    notify_target(created["id"])
    return created


def _stale_claim(found: dict) -> bool:
    reason = str(found.get("close_reason") or "")
    decided = found.get("decided_at")
    if found["status"] != "accepted" or not reason.startswith(CLAIM_PREFIX) or decided is None:
        return False
    if decided.tzinfo is None:
        decided = decided.replace(tzinfo=UTC)
    return datetime.now(UTC) - decided > CLAIM_STALE_AFTER


def _heal_interrupted(found: dict) -> dict:
    if not _stale_claim(found):
        return found
    app = _apps().get(found["app_id"])
    if app is None:
        return found
    from app.api.data_apps import release_op_lease, require_op_lease

    slug = app["slug"]
    try:
        holder = require_op_lease(slug)
    except HTTPException:
        return found
    try:
        offer = _offers().get(found["id"])
        app = _apps().get(found["app_id"])
        if offer is not None and app is not None and _stale_claim(offer):
            claim = str(offer["close_reason"])
            owner = str(app["owner_user_id"])
            if owner == str(offer["from_user_id"]):
                _offers().reopen_or_close(found["id"], str(offer.get("decided_by") or ""), claim)
            elif owner == str(offer["to_user_id"]):
                _offers().settle_claim(found["id"], claim)
    finally:
        release_op_lease(slug, holder)
    return _offers().get(found["id"]) or found


def _load_party(offer_id: str, actor_id: str, *, role: str) -> dict:
    found = _offers().get(offer_id)
    column = "to_user_id" if role == "to" else "from_user_id"
    if found is None or str(found[column]) != actor_id:
        raise _not_found()
    return _heal_interrupted(found)


def _is_replay(found: dict, status: str, actor_id: str) -> bool:
    return found["status"] == status and str(found.get("decided_by") or "") == actor_id


def get_offer(offer_id: str, actor_id: str) -> dict:
    found = _offers().get(offer_id)
    if found is None or actor_id not in (str(found["from_user_id"]), str(found["to_user_id"])):
        raise _not_found()
    return found


def pending_for_app(app_id: str, actor_id: str) -> dict | None:
    found = _offers().pending_for_app(None, app_id)
    if found is None or actor_id not in (str(found["from_user_id"]), str(found["to_user_id"])):
        return None
    return found


def list_pending(
    actor_id: str, *, direction: str, limit: int = LIST_LIMIT_MAX, offset: int = 0
) -> tuple[list[dict], bool]:
    bound = max(1, min(int(limit), LIST_LIMIT_MAX))
    column = "to_user_id" if direction == "incoming" else "from_user_id"
    rows = _offers().list_pending(**{column: actor_id}, limit=bound + 1, offset=offset)
    return rows[:bound], len(rows) > bound


def _person(user: dict | None, fallback_id: str) -> dict:
    return {
        "id": str((user or {}).get("id") or fallback_id),
        "name": (user or {}).get("name") or None,
        "email": (user or {}).get("email") or None,
    }


def present(found: dict) -> dict:
    users = _users()
    app = _apps().get(found["app_id"])
    current = _offers().get(found["id"]) or found
    pending = current["status"] == "pending"
    owner_data_access = bool(app is not None and data_identity_of(app) == "owner")
    receiver = users.get_by_id(found["to_user_id"])
    warning = None
    if pending and owner_data_access:
        sender = users.get_by_id(found["from_user_id"])
        stays_as = (
            str((sender or {}).get("email") or found["from_user_id"]) if current.get("keep_as_collaborator") else None
        )
        warning = owner_data_access_warning(str((receiver or {}).get("email") or "the new owner"), stays_as).replace(
            "Resend with confirm_owner_data_access=true, or switch the app to viewer identity first.",
            "Accepting means you agree to this.",
        )
    return {
        "id": found["id"],
        "app_slug": (app or {}).get("slug"),
        "app_name": (app or {}).get("name"),
        "from_user": _person(users.get_by_id(found["from_user_id"]), found["from_user_id"]),
        "to_user": _person(receiver, found["to_user_id"]),
        "message": current["message"],
        "status": current["status"],
        "close_reason": None if current["status"] == "accepted" else current.get("close_reason"),
        "keep_as_collaborator": bool(current.get("keep_as_collaborator")),
        "owner_data_access": owner_data_access,
        "owner_data_access_warning": warning,
        "created_at": current["created_at"],
        "decided_at": current.get("decided_at"),
    }


def resolve_offer_notice(offer_id: str, outcome: str, by_user_id: str | None) -> None:
    from app.notifications import resolve_notifications

    resolve_notifications(offer_notice_key(offer_id), outcome, by_user_id=by_user_id)


def decline(offer_id: str, actor_id: str) -> OfferResult:
    found = _load_party(offer_id, actor_id, role="to")
    result = _close_by_party(found, to="declined", actor_id=actor_id, outcome=OUTCOME_DECLINED)
    if result.changed:
        notify_outcome(offer_id)
    return result


def cancel(offer_id: str, actor_id: str) -> OfferResult:
    found = _load_party(offer_id, actor_id, role="from")
    return _close_by_party(found, to="cancelled", actor_id=actor_id, outcome=OUTCOME_CANCELLED)


def _close_by_party(found: dict, *, to: str, actor_id: str, outcome: str) -> OfferResult:
    if _is_replay(found, to, actor_id):
        return OfferResult(found, False)
    if found["status"] != "pending":
        raise _closed()
    offers = _offers()
    with offers.engine.begin() as conn:
        won = offers.transition(conn, found["id"], to=to, decided_by=actor_id)
    current = offers.get(found["id"]) or found
    if not won:
        if _is_replay(current, to, actor_id):
            return OfferResult(current, False)
        raise _closed()
    resolve_offer_notice(found["id"], outcome, actor_id)
    return OfferResult(current, True)


def _close_now(found: dict, status: str, reason: str) -> None:
    offers = _offers()
    with offers.engine.begin() as conn:
        won = offers.transition(conn, found["id"], to=status, decided_by=None, close_reason=reason)
    if won:
        settle_closed([found["id"]], reason, app_id=found["app_id"])


def accept(offer_id: str, actor_id: str, *, confirm_owner_data_access: bool = False) -> OfferResult:
    from app.auth.access import can_access

    found = _load_party(offer_id, actor_id, role="to")
    if _is_replay(found, "accepted", actor_id):
        return OfferResult(found, False)
    if found["status"] != "pending":
        raise _closed()
    app = _apps().get(found["app_id"])
    if app is None:
        _close_now(found, "closed", "purged")
        raise _closed()
    if app.get("trashed_at") is not None:
        _close_now(found, "closed", "trashed")
        raise _closed()
    if str(app["owner_user_id"]) != str(found["from_user_id"]):
        _close_now(found, "closed", "owner_changed")
        raise _closed()
    users = _users()
    sender, receiver = users.get_by_id(found["from_user_id"]), users.get_by_id(actor_id)
    if sender is None or sender.get("active") is False or receiver is None or receiver.get("active") is False:
        _close_now(found, "cancelled", "deactivated")
        raise _closed()
    if data_identity_of(app) == "owner" and not confirm_owner_data_access:
        raise OfferError(
            "transfer_needs_confirmation",
            409,
            owner_data_access_warning(
                str(receiver.get("email") or actor_id),
                str(sender.get("email") or found["from_user_id"]) if found.get("keep_as_collaborator") else None,
            ),
            hint="accept again with confirm_owner_data_access=true",
        )
    can_deploy = bool(can_access(actor_id, "data_app_authoring", "data_app_authoring"))
    offers = _offers()
    claimed = False
    claim_reason = f"{CLAIM_PREFIX}{secrets.token_hex(8)}"

    def claim(fresh: dict) -> None:
        nonlocal claimed
        if fresh.get("trashed_at") is not None:
            raise HTTPException(status_code=409, detail="transfer_closed")
        if data_identity_of(fresh) == "owner" and not confirm_owner_data_access:
            raise OfferError(
                "transfer_needs_confirmation",
                409,
                owner_data_access_warning(
                    str(receiver.get("email") or actor_id),
                    str(sender.get("email") or found["from_user_id"]) if found.get("keep_as_collaborator") else None,
                ),
                hint="accept again with confirm_owner_data_access=true",
            )
        with offers.engine.begin() as conn:
            if not offers.transition(conn, offer_id, to="accepted", decided_by=actor_id, close_reason=claim_reason):
                raise HTTPException(status_code=409, detail="transfer_closed")
        claimed = True

    try:
        outcome = transfer_owner(
            app,
            actor_id,
            by_user_id=actor_id,
            keep_previous_as_collaborator=bool(found.get("keep_as_collaborator")),
            except_offer_id=offer_id,
            claim=claim,
            while_held=lambda fresh: _redeploy(fresh, can_deploy),
        )
    except Exception as exc:
        if claimed:
            moved = _apps().get(found["app_id"])
            if moved is None or str(moved["owner_user_id"]) != actor_id:
                offers.reopen_or_close(offer_id, actor_id, claim_reason)
        else:
            current = offers.get(offer_id)
            if current is not None and _is_replay(current, "accepted", actor_id):
                return OfferResult(current, False)
        if isinstance(exc, HTTPException):
            raise _from_http(exc) from exc
        raise
    offers.settle_claim(offer_id, claim_reason)
    resolve_offer_notice(offer_id, OUTCOME_ACCEPTED, actor_id)
    current = offers.get(offer_id) or found
    redeployed = bool(outcome.held_result and outcome.held_result.get("ok"))
    notify_outcome(offer_id)
    return OfferResult(
        current,
        True,
        redeploy_required=outcome.redeploy_required and not redeployed,
        redeployed=redeployed,
        new_owner_can_deploy=can_deploy,
    )


def _from_http(exc: HTTPException) -> OfferError:
    detail = exc.detail if isinstance(exc.detail, str) else str((exc.detail or {}).get("error", "error"))
    if detail in ("app_ownership_changed", "transfer_closed"):
        return _closed()
    return OfferError(detail, exc.status_code, detail.replace("_", " "))


def _redeploy(app: dict, can_deploy: bool) -> dict:
    if service_account_of(app) is not None:
        return {"triggered": False, "ok": False}
    if not can_deploy or not (app.get("deployed_sha") or app.get("last_deploy_at")):
        return {"triggered": False, "ok": False}
    from app.api.data_apps import _await_container_ready, _deploy_wait_seconds, redeploy_current
    from src.data_apps import alerts as app_alerts

    repo = _apps()
    try:
        repo.set_state(app["id"], "deploying", "starting after the ownership change")
        redeploy_current(app)
        repo.set_state(app["id"], "deploying", "starting")
        readiness = _await_container_ready(app["slug"], _deploy_wait_seconds())
        if readiness == "failed":
            app_alerts.mark_error(
                repo, app["id"], "container exited after the ownership change", reason_code="owner_change_redeploy"
            )
            return {"triggered": True, "ok": False}
        if readiness == "ready":
            repo.set_state(app["id"], "running")
        return {"triggered": True, "ok": True}
    except Exception:
        logger.warning("ownership offer: redeploy failed for %s", app.get("slug"), exc_info=True)
        current = repo.get(app["id"])
        if current is not None and current.get("state") == "deploying":
            repo.set_state(app["id"], "stopped", STOPPED_NOTE)
        return {"triggered": True, "ok": False}


def close_pending_for_app(app_id: str, reason: str, *, except_id: str | None = None) -> list[str]:
    from src.repositories import RequiresPostgresBackend

    try:
        offers = _offers()
    except RequiresPostgresBackend:
        return []
    with offers.engine.begin() as conn:
        ids = offers.close_pending_for_app_in(conn, app_id, reason, except_id=except_id)
    settle_closed(ids, reason, app_id=app_id)
    return ids


def pending_ids(app_id: str) -> list[str]:
    from src.repositories import RequiresPostgresBackend

    try:
        return _offers().pending_ids_for_app(app_id)
    except RequiresPostgresBackend:
        return []
    except Exception:
        logger.warning("data-app ownership offers: could not list pending offers for %s", app_id, exc_info=True)
        return []


def settle_closed(offer_ids: list[str], reason: str, *, app_id: str | None = None) -> None:
    from src.audit_helpers import log_safe

    outcome = _CLOSE_OUTCOME.get(reason, _DEFAULT_CLOSE_OUTCOME)
    for offer_id in offer_ids:
        try:
            resolve_offer_notice(offer_id, outcome, None)
            log_safe(
                user_id=None,
                action="data_app.ownership.offer_close",
                resource=f"data_app:{app_id}" if app_id else None,
                params={"offer_id": offer_id, "close_reason": reason},
            )
        except Exception:
            logger.warning("data-app ownership offers: could not settle closed offer %s", offer_id, exc_info=True)


def cancel_for_user(user_id: str, reason: str) -> list[str]:
    from src.repositories import RequiresPostgresBackend

    try:
        offers = _offers()
    except RequiresPostgresBackend:
        return []
    with offers.engine.begin() as conn:
        ids = offers.cancel_pending_for_user_in(conn, user_id, reason)
    settle_closed(ids, reason)
    return ids


def pending_ids_for_user(user_id: str) -> list[str]:
    from src.repositories import RequiresPostgresBackend

    try:
        offers = _offers()
    except RequiresPostgresBackend:
        return []
    ids: list[str] = []
    for column in ("to_user_id", "from_user_id"):
        offset = 0
        while True:
            rows = offers.list_pending(**{column: user_id}, limit=200, offset=offset)
            ids += [r["id"] for r in rows]
            if len(rows) < 200:
                break
            offset += 200
    return list(dict.fromkeys(ids))


def resolve_notices_of_deleted(offer_ids: list[str]) -> None:
    for offer_id in offer_ids:
        resolve_offer_notice(offer_id, _DEFAULT_CLOSE_OUTCOME, None)


def _one_line(value: str | None) -> str:
    return " ".join((value or "").split())


def notify_target(offer_id: str) -> None:
    try:
        from app.notifications import publish_notification
        from src.notification_wording import person_name, row_body

        found = _offers().get(offer_id)
        if found is None or found["status"] != "pending":
            return
        app = _apps().get(found["app_id"])
        sender = _users().get_by_id(found["from_user_id"])
        target = _users().get_by_id(found["to_user_id"])
        if app is None or sender is None or target is None or target.get("active") is False:
            return
        publish_notification(
            str(target["id"]),
            {
                "kind": KIND_OFFER,
                "offer_id": offer_id,
                "app_slug": app["slug"],
                "url": "/apps?offers=1",
                "title": _one_line(app.get("name") or app["slug"]),
                "body": row_body("Offers you ownership", person_name(sender)),
                "event_key": offer_notice_key(offer_id),
                "target_type": TARGET_TYPE,
                "target_id": offer_id,
            },
        )
        current = _offers().get(offer_id)
        if current is None or current["status"] != "pending":
            resolve_offer_notice(offer_id, "No longer open", None)
    except Exception:
        logger.warning("data-app ownership offer: notification failed for %s", offer_id, exc_info=True)


def notify_outcome(offer_id: str) -> None:
    try:
        from app.notifications import publish_notification
        from src.notification_wording import person_name, row_body

        found = _offers().get(offer_id)
        if found is None or found["status"] not in ("accepted", "declined"):
            return
        app = _apps().get(found["app_id"])
        owner = _users().get_by_id(found["from_user_id"])
        answerer = _users().get_by_id(found["to_user_id"])
        if app is None or owner is None or owner.get("active") is False:
            return
        accepted = found["status"] == "accepted"
        publish_notification(
            str(owner["id"]),
            {
                "kind": KIND_ANSWERED,
                "offer_id": offer_id,
                "app_slug": app["slug"],
                "url": f"/apps/detail/{app['slug']}",
                "title": _one_line(app.get("name") or app["slug"]),
                "body": row_body("Accepted" if accepted else "Declined", person_name(answerer)),
                "event_key": f"data_app_ownership_offer:{offer_id}:answered",
                "target_type": TARGET_TYPE,
                "target_id": offer_id,
            },
        )
    except Exception:
        logger.warning("data-app ownership offer: outcome notification failed for %s", offer_id, exc_info=True)
