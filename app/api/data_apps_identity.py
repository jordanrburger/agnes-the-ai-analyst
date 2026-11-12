from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from app.auth.access import is_admin_session
from src.data_apps.identity import (
    SERVICE_IDENTITY_SWITCH,
    data_identity_of,
    data_identity_value,
    draft_identity_for,
    service_account_id_of,
    service_account_identity,
    service_identity_enabled,
)


@dataclass(frozen=True)
class IdentityChange:
    previous: str
    target: str

    @property
    def changes(self) -> bool:
        return self.previous != self.target

    @property
    def previous_account(self) -> str | None:
        return service_account_id_of(self.previous)

    @property
    def target_account(self) -> str | None:
        return service_account_id_of(self.target)

    @property
    def target_kind(self) -> str:
        return data_identity_of({"data_identity": self.target})

    @property
    def audit_action(self) -> str:
        if self.target_account is not None:
            return "data_app.identity_bound"
        if self.previous_account is not None:
            return "data_app.identity_unbound"
        return "data_app.data_identity_changed"


def _admin_only() -> HTTPException:
    return HTTPException(
        status_code=403,
        detail={
            "error": "data_identity_admin_only",
            "hint": "Only an admin binds an app to a service account or moves it off one.",
        },
    )


def _switched_off() -> HTTPException:
    from app.api.server_config_layout import setting_path
    from app.switches import get_switch

    return HTTPException(
        status_code=409,
        detail={
            "error": "data_app_service_identity_disabled",
            "message": "Running an app as a service account is switched off on this instance; an admin turns it on "
            "in Instance settings.",
            "setting_href": setting_path(".".join(get_switch(SERVICE_IDENTITY_SWITCH).config_keys)),
        },
    )


def _unknown_account(ref: str) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={
            "error": "service_account_unknown",
            "service_account": ref,
            "message": f"No active service account has the id or slug {ref!r}: name one with "
            "service_account:<id> or service_account:<slug>.",
        },
    )


def _resolved_target(requested: str, previous: str) -> str:
    from src.service_accounts import active_service_account

    ref = service_account_id_of(requested)
    if ref is None or requested == previous:
        return requested
    account = active_service_account(ref)
    if account is None:
        raise _unknown_account(ref)
    return service_account_identity(str(account["id"]))


def plan_identity_change(user: dict, row: dict, requested: str) -> IdentityChange:
    from app.auth.super_admin import guard_protected_account

    previous = data_identity_value(row)
    naming_account = service_account_id_of(requested) is not None and requested != previous
    if naming_account and not is_admin_session(user):
        raise _admin_only()
    change = IdentityChange(previous, _resolved_target(requested, previous))
    if not change.changes:
        return change
    if change.previous_account is not None and not is_admin_session(user):
        raise _admin_only()
    if change.target_account is not None:
        if not service_identity_enabled():
            raise _switched_off()
        guard_protected_account(change.target_account, user)
    return change


def _revoke_runtime_credentials(row: dict, *holders: str | None) -> None:
    from app.api.data_apps import _revoke_container_git_tokens_for_row, _revoke_quietly
    from app.services.data_app_jobs import revoke_running_run_credentials

    if row.get("service_token_id"):
        _revoke_quietly(row["service_token_id"])
    _revoke_container_git_tokens_for_row(row, holders=holders)
    revoke_running_run_credentials(row)


def revoke_account_credentials(account_id: str) -> list[str]:
    from src.repositories import data_apps_repo, use_pg

    if not use_pg():
        return []
    revoked: list[str] = []
    for row in data_apps_repo().list_for_service_account(account_id):
        _revoke_runtime_credentials(row, account_id)
        revoked.append(row["slug"])
    return revoked


async def apply_identity_change(repo: Any, conn: Any, user: dict, row: dict, change: IdentityChange) -> dict:
    from app.api.data_apps import (
        _audit,
        _propagate_data_identity_to_drafts,
        _redeploy_for_data_identity_locked,
    )
    from app.services.data_app_jobs import report_job_problems

    if not change.changes:
        return {"triggered": False}
    slug = row["slug"]
    repo.set_data_identity(slug, change.target)
    if change.previous_account is not None or change.target_account is not None:
        await run_in_threadpool(_revoke_runtime_credentials, row, change.previous_account, change.target_account)
        await run_in_threadpool(report_job_problems, [row["id"]])
    redeploy = await _redeploy_for_data_identity_locked(repo.get_by_slug(slug) or row)
    draft_outcomes = await _propagate_data_identity_to_drafts(repo, row, draft_identity_for(change.target))
    if draft_outcomes:
        redeploy = {**redeploy, "drafts": draft_outcomes}
    params: dict[str, Any] = {
        "from": change.previous,
        "to": change.target,
        "redeploy": redeploy,
        "drafts": [outcome["slug"] for outcome in draft_outcomes],
    }
    account_id = change.target_account or change.previous_account
    if account_id is not None:
        params["account_id"] = account_id
    _audit(conn, user["id"], change.audit_action, f"data_app:{slug}", params)
    return redeploy
