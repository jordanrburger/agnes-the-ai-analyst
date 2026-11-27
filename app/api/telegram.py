"""Telegram integration endpoints — verify, unlink, status."""

from typing import Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.dependencies import _get_db, get_current_user
from services.telegram_bot.storage import ChatLinkedElsewhere, PairingThrottled, link_account
from src.audit_helpers import log_safe
from src.repositories import notifications_telegram_repo

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


class VerifyRequest(BaseModel):
    code: str


class TelegramVerifyResponse(BaseModel):
    status: Literal["linked"]
    chat_id: int | str


class TelegramUnlinkResponse(BaseModel):
    status: Literal["unlinked"]


class TelegramStatusResponse(BaseModel):
    linked: bool
    chat_id: int | str | None = None
    linked_at: str | None = None


@router.post("/verify", response_model=TelegramVerifyResponse)
def telegram_verify(
    request: VerifyRequest,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Verify a code to link Telegram account."""
    try:
        chat_id = link_account(user["id"], request.code)
    except PairingThrottled as exc:
        raise HTTPException(
            status_code=429,
            detail="Too many failed code attempts; wait a few minutes and try again",
        ) from exc
    except ChatLinkedElsewhere as exc:
        raise HTTPException(
            status_code=409,
            detail="This Telegram chat is linked to another account; unlink it there, then send /start for a new code",
        ) from exc
    if chat_id is None:
        raise HTTPException(status_code=400, detail="Invalid or expired code")

    log_safe(user_id=user["id"], action="telegram.bind", params={"chat_id": chat_id})
    return {"status": "linked", "chat_id": chat_id}


@router.post("/unlink", response_model=TelegramUnlinkResponse)
def telegram_unlink(
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Unlink Telegram account."""
    tg_repo = notifications_telegram_repo()
    tg_repo.unlink_user(user["id"])
    return {"status": "unlinked"}


@router.get("/status", response_model=TelegramStatusResponse, response_model_exclude_unset=True)
def telegram_status(
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Get current Telegram link status."""
    tg_repo = notifications_telegram_repo()
    link = tg_repo.get_link(user["id"])
    if link:
        return {"linked": True, "chat_id": link["chat_id"], "linked_at": str(link.get("linked_at", ""))}
    return {"linked": False}
