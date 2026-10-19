from __future__ import annotations

import logging

from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination

logger = logging.getLogger(__name__)

PRESENCE_TTL_S = 45
PRESENCE_REFRESH_S = 15


def presence_key(chat_id: str, email: str) -> str:
    return f"push:presence:{chat_id}:{email.strip().lower()}"


def card_key(chat_id: str, request_id: str) -> str:
    return f"push:card:{chat_id}:{request_id}"


def mark_present(chat_id: str, email: str) -> None:
    try:
        coordination().kv_set(presence_key(chat_id, email), "1", ttl_s=PRESENCE_TTL_S)
    except CoordinationUnavailable:
        logger.warning("push presence not stored for %s: coordination backend unavailable", chat_id)


def clear_present(chat_id: str, email: str) -> None:
    try:
        coordination().kv_delete(presence_key(chat_id, email))
    except CoordinationUnavailable:
        logger.warning("push presence not cleared for %s: coordination backend unavailable", chat_id)


def is_present(chat_id: str, email: str) -> bool:
    try:
        return coordination().kv_get(presence_key(chat_id, email)) is not None
    except CoordinationUnavailable:
        logger.warning("push presence unreadable for %s: coordination backend unavailable", chat_id)
        return False


def mark_card_pending(chat_id: str, request_id: str, ttl_s: int) -> None:
    try:
        coordination().kv_set(card_key(chat_id, request_id), "1", ttl_s=max(1, ttl_s))
    except CoordinationUnavailable:
        logger.warning("push card marker not stored for %s: coordination backend unavailable", chat_id)


def clear_card_pending(chat_id: str, request_id: str) -> None:
    try:
        coordination().kv_delete(card_key(chat_id, request_id))
    except CoordinationUnavailable:
        logger.warning("push card marker not cleared for %s: coordination backend unavailable", chat_id)


def is_card_pending(chat_id: str, request_id: str) -> bool:
    try:
        return coordination().kv_get(card_key(chat_id, request_id)) is not None
    except CoordinationUnavailable:
        logger.warning("push card marker unreadable for %s: coordination backend unavailable", chat_id)
        return False
