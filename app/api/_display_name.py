from __future__ import annotations

from fastapi import HTTPException

from app.api._plain_name import raw_too_long, refuse_nul
from src.plain_text import is_plain_text

DISPLAY_NAME_MAX_LEN = 120


def normalize_display_name(raw: str) -> str:
    if raw_too_long(raw, DISPLAY_NAME_MAX_LEN):
        raise HTTPException(
            status_code=422,
            detail=f"Display name cannot be longer than {DISPLAY_NAME_MAX_LEN} characters",
        )
    refuse_nul(raw)
    name = raw.strip()
    if not name.replace("\u200d", "").strip():
        raise HTTPException(status_code=422, detail="Display name cannot be empty")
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
