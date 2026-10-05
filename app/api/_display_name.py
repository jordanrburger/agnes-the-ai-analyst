from __future__ import annotations

from fastapi import HTTPException

DISPLAY_NAME_MAX_LEN = 120


def normalize_display_name(raw: str) -> str:
    name = raw.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Display name cannot be empty")
    if len(name) > DISPLAY_NAME_MAX_LEN:
        raise HTTPException(
            status_code=422,
            detail=f"Display name cannot be longer than {DISPLAY_NAME_MAX_LEN} characters",
        )
    return name
