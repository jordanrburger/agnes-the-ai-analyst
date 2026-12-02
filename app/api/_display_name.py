from __future__ import annotations

from fastapi import HTTPException

from app.api._plain_name import raw_too_long, refuse_nul
from src.plain_text import has_visible_character, is_plain_text

DISPLAY_NAME_MAX_LEN = 120


def require_visible_display_name(name: str) -> None:
    if not has_visible_character(name):
        raise HTTPException(status_code=422, detail="Display name cannot be empty")


def normalize_display_name(raw: str) -> str:
    if raw_too_long(raw, DISPLAY_NAME_MAX_LEN):
        raise HTTPException(
            status_code=422,
            detail=f"Display name cannot be longer than {DISPLAY_NAME_MAX_LEN} characters",
        )
    refuse_nul(raw)
    name = raw.strip()
    require_visible_display_name(name)
    if len(name) > DISPLAY_NAME_MAX_LEN:
        raise HTTPException(
            status_code=422,
            detail=f"Display name cannot be longer than {DISPLAY_NAME_MAX_LEN} characters",
        )
    if not is_plain_text(raw):
        raise HTTPException(
            status_code=422,
            detail="Display name must be plain text: no line breaks, tabs, control or invisible formatting characters",
        )
    return name
