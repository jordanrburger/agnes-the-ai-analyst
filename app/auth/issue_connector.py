from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException

from app.auth.dependencies import get_current_user
from app.auth.token_scopes import ISSUE_CONNECTOR_SCOPE
from src.issue_connectors import connectors_on
from src.service_accounts import is_service_account


def connector_error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": code, "message": message})


def connectors_off() -> HTTPException:
    return connector_error(404, "not_found", "Issue Connectors are switched off on this instance.")


def require_issue_connector(user: dict = Depends(get_current_user)) -> dict[str, Any]:
    if not connectors_on():
        raise connectors_off()
    from src.repositories import issue_connectors_repo

    is_connector_token = (
        isinstance(user, dict)
        and is_service_account(user)
        and ISSUE_CONNECTOR_SCOPE in (user.get("token_scopes") or ())
    )
    connector = issue_connectors_repo().get_by_service_account(user["id"]) if is_connector_token else None
    if connector is None:
        raise connector_error(403, "not_a_connector", "Only an Issue Connector's own token may call this.")
    if not connector["enabled"]:
        raise connector_error(403, "connector_disabled", "An admin has disabled this Issue Connector.")
    return connector
