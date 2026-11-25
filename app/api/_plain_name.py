from __future__ import annotations

from fastapi import HTTPException

from app.middleware.nul_character import NulCharacterRefused
from src.plain_text import is_plain_text, to_plain_text

PLAIN_NAME_MAX_LENGTH = 200
NOT_PLAIN_DETAIL = "name must be plain text: no line breaks, tabs, control or invisible formatting characters"
RAW_LENGTH_FACTOR = 4


def raw_too_long(raw: str, max_length: int) -> bool:
    return len(raw) > max_length * RAW_LENGTH_FACTOR


def refuse_nul(raw: str) -> None:
    if "\x00" in raw:
        raise NulCharacterRefused()


def plain_name(raw: str, max_length: int = PLAIN_NAME_MAX_LENGTH) -> str:
    if raw_too_long(raw, max_length):
        raise HTTPException(status_code=422, detail=f"name must be at most {max_length} characters")
    refuse_nul(raw)
    name = raw.strip()
    if len(name) > max_length:
        raise HTTPException(status_code=422, detail=f"name must be at most {max_length} characters")
    if not is_plain_text(raw):
        raise HTTPException(status_code=422, detail=NOT_PLAIN_DETAIL)
    if not name.replace("\u200d", "").strip():
        raise HTTPException(status_code=400, detail="name is required")
    return name


def is_plain_name(raw: str, max_length: int = PLAIN_NAME_MAX_LENGTH) -> bool:
    try:
        plain_name(raw, max_length)
    except HTTPException:
        return False
    return True


def server_plain_name(text: str, max_length: int = PLAIN_NAME_MAX_LENGTH) -> str:
    name = " ".join(to_plain_text(text[: max_length * RAW_LENGTH_FACTOR]).split())[:max_length].strip()
    return name if name.replace("\u200d", "").strip() else ""
