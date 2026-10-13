from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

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
