from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException

from src.data_apps import alerts as app_alerts
from src.data_apps.identity import service_account_of

logger = logging.getLogger(__name__)

STOPPED_NOTE = "Credentials revoked for an ownership transfer; redeploy to start it again."


@dataclass
class TransferOutcome:
    row: dict
    previous_owner_id: str
    new_owner_id: str
    moved: int
    held_result: Any = None

    @property
    def drafts_moved(self) -> int:
        return max(0, self.moved - 1)

    @property
    def redeploy_required(self) -> bool:
        return service_account_of(self.row) is None


def transfer_owner(
    row: dict,
    new_id: str,
    *,
    by_user_id: str,
    keep_previous_as_collaborator: bool = False,
    except_offer_id: str | None = None,
    claim: Callable[[dict], None] | None = None,
    while_held: Callable[[dict], Any] | None = None,
) -> TransferOutcome:
    from app.api.data_apps import (
        _revoke_job_credentials,
        _runner,
        release_op_lease,
        require_op_lease,
        revoke_app_credentials_or_raise,
    )
    from src.data_apps.runner_client import RunnerError, RunnerUnavailable
    from src.repositories import RequiresPostgresBackend, data_app_collaborators_repo, data_apps_repo

    slug = row["slug"]
    previous_id = str(row["owner_user_id"])
    held: list[tuple[str, str]] = []
    held_result: Any = None
    try:
        held.append((slug, require_op_lease(slug)))
        row = data_apps_repo().get(row["id"]) or row
        if str(row["owner_user_id"]) != previous_id:
            raise HTTPException(status_code=409, detail="app_ownership_changed")
        if claim is not None:
            claim(row)
        for draft in data_apps_repo().list_drafts(row["id"]):
            held.append((draft["slug"], require_op_lease(draft["slug"])))
        drafts = data_apps_repo().list_drafts(row["id"])
        targets = ([row] if service_account_of(row) is None else []) + drafts
        for target_row in targets:
            try:
                revoke_app_credentials_or_raise(target_row)
                if target_row is row:
                    _revoke_job_credentials(row)
            except Exception as exc:
                logger.warning("transfer: credential revocation failed for %s", target_row["slug"], exc_info=True)
                raise HTTPException(status_code=503, detail="credential_revocation_failed") from exc
            data_apps_repo().update(target_row["id"], service_token_id="")
            try:
                _runner().stop(target_row["slug"], "recreate")
            except (RunnerUnavailable, RunnerError):
                logger.warning("transfer: runner stop failed for %s (continuing)", target_row["slug"])
            data_apps_repo().set_state(target_row["id"], "stopped", STOPPED_NOTE)
        moved = data_apps_repo().transfer_owner(row["id"], new_id)
        app_alerts.on_owner_changed(row["id"], by_user_id=by_user_id)
        try:
            from src.data_apps import notifications_service

            notifications_service.close_after_transfer(row, new_id, "The app changed owner")
        except Exception:
            logger.warning("transfer: closing the app's notices failed for %s", slug, exc_info=True)
        try:
            collaborators = data_app_collaborators_repo()
            keep = [
                (r["principal_type"], r["principal_id"])
                for r in collaborators.list_for_app(row["id"])
                if not (r["principal_type"] == "user" and str(r["principal_id"]) == new_id)
            ]
            if keep_previous_as_collaborator and ("user", previous_id) not in keep:
                keep.append(("user", previous_id))
            collaborators.replace_for_app(row["id"], keep, by_user_id)
        except RequiresPostgresBackend:
            pass
        close_offers(row["id"], "owner_changed", except_id=except_offer_id)
        if while_held is not None:
            fresh = data_apps_repo().get(row["id"]) or row
            held_result = while_held(fresh)
    finally:
        for held_slug, held_holder in reversed(held):
            release_op_lease(held_slug, held_holder)
    return TransferOutcome(
        row=row, previous_owner_id=previous_id, new_owner_id=new_id, moved=moved, held_result=held_result
    )


def owner_data_access_warning(new_owner_label: str, stays_as: str | None = None) -> str:
    stays = (
        f" {stays_as} stays on as a collaborator and can change the app's code, which then reads what you can reach."
        if stays_as
        else ""
    )
    return (
        "This app reads data with its owner's access. After the transfer it reads what "
        f"{new_owner_label} can reach, and anyone who can open it sees that.{stays} "
        "Resend with confirm_owner_data_access=true, or switch the app to viewer identity first."
    )


def close_offers(app_id: str, reason: str, *, except_id: str | None = None) -> None:
    try:
        from src.data_apps import ownership_offers

        ownership_offers.close_pending_for_app(app_id, reason, except_id=except_id)
    except Exception:
        logger.warning("transfer: closing the pending offers of app %s failed", app_id, exc_info=True)


def offer_ids_of(app_id: str) -> list[str]:
    from src.data_apps import ownership_offers

    return ownership_offers.pending_ids(app_id)


def settle_deleted_offers(offer_ids: list[str], app_id: str) -> None:
    if not offer_ids:
        return
    try:
        from src.data_apps import ownership_offers

        ownership_offers.settle_closed(offer_ids, "purged", app_id=app_id)
    except Exception:
        logger.warning("transfer: settling the offers of deleted app %s failed", app_id, exc_info=True)
