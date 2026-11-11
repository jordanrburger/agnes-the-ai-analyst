from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

MESSAGES: dict[str, str] = {
    "live_data": "This artifact has live data.",
    "shared_identity_inactive": (
        "Its live data runs under an account that is inactive or missing; the data stays held until someone "
        "with manage rights picks an active backing account in data settings."
    ),
    "shared_audience": (
        "The transfer is refused if the backing account does not cover everyone the artifact reaches under the new owner."
    ),
    "viewer_author_not_approved": (
        "Per-reader data stays held because the author of the current version is no longer an approved live-data "
        "author; an approved author has to publish a new version, which gets its own security review."
    ),
    "workflow": (
        "This is a workflow: it is paused, open approvals and tasks are voided, consents lapse, deputies are removed "
        "and its webhook and trigger configuration is dropped."
    ),
    "expiry_reminder_agent": "Its expiry reminder agent is cleared.",
    "agent_content_grants": (
        "Agent content grants given by the previous owner stop applying; the new owner grants them again."
    ),
    "owner_only_pin": "This is a personal Home pin; its owner-only data stops after the transfer.",
}


class Lookups:
    def __init__(self) -> None:
        self._active: dict[str, bool] = {}
        self._approved: dict[str, bool] = {}

    def user_active(self, user_id: str | None) -> bool:
        if not user_id:
            return False
        key = str(user_id)
        if key not in self._active:
            from src.repositories import users_repo

            user = users_repo().get_by_id(key)
            self._active[key] = bool(user and user.get("active", True) and not user.get("deactivated_at"))
        return self._active[key]

    def author_approved(self, user_id: str | None) -> bool:
        key = str(user_id or "")
        if key not in self._approved:
            from src.artifacts.viewer_authors import is_approved_author

            self._approved[key] = is_approved_author(user_id)
        return self._approved[key]


def handover_warnings(row: dict[str, Any], lookups: Lookups) -> list[dict[str, str]]:
    codes: list[str] = []
    mode = row.get("data_mode") or "none"
    if mode != "none":
        codes.append("live_data")
    if mode == "shared":
        if not lookups.user_active(row.get("data_identity_user_id")):
            codes.append("shared_identity_inactive")
        codes.append("shared_audience")
    if mode == "viewer" and not lookups.author_approved(row.get("head_author_user_id")):
        codes.append("viewer_author_not_approved")
    if row.get("is_workflow"):
        codes.append("workflow")
    if row.get("expiry_reminder_agent_id"):
        codes.append("expiry_reminder_agent")
    if row.get("has_agent_content_grants"):
        codes.append("agent_content_grants")
    if row.get("owner_only_pin"):
        codes.append("owner_only_pin")
    return [{"code": code, "message": MESSAGES[code]} for code in codes]


def safe_handover_warnings(row: dict[str, Any] | None, lookups: Lookups) -> list[dict[str, str]]:
    if row is None:
        return []
    try:
        return handover_warnings(row, lookups)
    except Exception:
        log.exception("artifact handover: could not compute warnings for %s", row.get("id"))
        return []


def with_pin_flag(repo: Any, row: dict[str, Any]) -> dict[str, Any]:
    from src.artifacts.owner_only_data import is_chat_pin, owner_only_chat_live_data

    if not is_chat_pin(row):
        return row
    try:
        pub = repo.get(row["id"])
        version = repo.get_version(row["id"], pub["head_version"]) if pub and pub.get("head_version") else None
        flagged = bool(pub) and owner_only_chat_live_data(pub, version)
    except Exception:
        log.exception("artifact handover: could not evaluate the pin rule for %s", row.get("id"))
        flagged = False
    return {**row, "owner_only_pin": flagged}


def warning_context(repo: Any, artifact_id: str) -> dict[str, Any] | None:
    row = repo.handover_rows([artifact_id]).get(artifact_id)
    return with_pin_flag(repo, row) if row else None
