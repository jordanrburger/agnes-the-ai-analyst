from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import switches
from app.auth.dependencies import require_session_or_user_pat
from src.audit_helpers import log_safe
from src.repositories import user_preferences_repo

router = APIRouter(prefix="/api/me/preferences", tags=["me-preferences"])

current_user = require_session_or_user_pat()


class PreferredLanguage(BaseModel):
    """The caller's preferred language: `cs`, `en`, or null when not set."""

    language: Literal["cs", "en"] | None = None


@router.get("/language", response_model=PreferredLanguage)
def get_preferred_language(user: dict = Depends(current_user)) -> PreferredLanguage:
    """The caller's preferred language. It sets the language of the phone-number verification call and of voice calls with agents."""
    return PreferredLanguage(language=user_preferences_repo().get_language(str(user["id"])))


@router.put("/language", response_model=PreferredLanguage)
def set_preferred_language(body: PreferredLanguage, user: dict = Depends(current_user)) -> PreferredLanguage:
    """Set or clear the caller's preferred language. Null clears it, so calls fall back to the browser language or the phone number's country."""
    language = user_preferences_repo().set_language(str(user["id"]), body.language)
    log_safe(
        user_id=user["id"],
        action="user.language.update",
        resource=f"user:{user['id']}",
        params={"language": language},
    )
    return PreferredLanguage(language=language)


class ArtifactCommentEmails(BaseModel):
    """Which artifact comments email the caller: `all` (mentions and replies in threads they started or replied in), `mentions` or `none`."""

    artifact_comment_emails: Literal["all", "mentions", "none"]


def _require_artifact_comment_emails() -> None:
    if not switches.switch_value("artifact_comment_emails"):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "artifact_comment_emails_disabled",
                "message": "artifact comment emails are switched off on this instance",
            },
        )


@router.get("/artifact-comment-emails", response_model=ArtifactCommentEmails)
def get_artifact_comment_emails(user: dict = Depends(current_user)) -> ArtifactCommentEmails:
    """Which artifact comments email the caller. `all` until they choose otherwise."""
    _require_artifact_comment_emails()
    return ArtifactCommentEmails(
        artifact_comment_emails=user_preferences_repo().get_artifact_comment_emails(str(user["id"]))
    )


@router.put("/artifact-comment-emails", response_model=ArtifactCommentEmails)
def set_artifact_comment_emails(
    body: ArtifactCommentEmails, user: dict = Depends(current_user)
) -> ArtifactCommentEmails:
    """Choose which artifact comments email the caller: `all`, `mentions` or `none`. `none` also stops mention emails; Agnes notifications are unchanged."""
    _require_artifact_comment_emails()
    value = user_preferences_repo().set_artifact_comment_emails(str(user["id"]), body.artifact_comment_emails)
    log_safe(
        user_id=user["id"],
        action="user.artifact_comment_emails.update",
        resource=f"user:{user['id']}",
        params={"artifact_comment_emails": value},
    )
    return ArtifactCommentEmails(artifact_comment_emails=value)
