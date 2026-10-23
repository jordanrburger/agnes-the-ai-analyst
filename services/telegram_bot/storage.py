import logging
import secrets
import string

from . import config

logger = logging.getLogger(__name__)


class PairingThrottled(Exception):
    pass


class ChatLinkedElsewhere(Exception):
    pass


def username_to_email(username: str, domain_suffix: str) -> str:
    if domain_suffix and "@" not in username:
        return f"{username}@{domain_suffix}"
    return username


def email_to_username(email: str, domain_suffix: str) -> str:
    if domain_suffix:
        local, sep, domain = email.rpartition("@")
        if sep and domain.lower() == domain_suffix.lower():
            return local.lower()
    return email


def _active_user(user: dict | None) -> dict | None:
    if not user or user.get("active") is False:
        return None
    return user


def get_chat_id(username: str, domain_suffix: str) -> int | None:
    from src.repositories import notifications_telegram_repo, users_repo

    user = _active_user(users_repo().get_by_email_ci(username_to_email(username, domain_suffix)))
    if not user:
        return None
    link = notifications_telegram_repo().get_link(user["id"])
    if not link or int(link["chat_id"]) <= 0:
        return None
    return int(link["chat_id"])


def get_username_by_chat_id(chat_id: int, domain_suffix: str) -> str | None:
    from src.repositories import notifications_telegram_repo, users_repo

    if chat_id <= 0:
        return None
    link = notifications_telegram_repo().get_by_chat_id(chat_id)
    if not link:
        return None
    user = _active_user(users_repo().get_by_id(link["user_id"]))
    if not user or not user.get("email"):
        return None
    return email_to_username(user["email"], domain_suffix)


def get_linked_user_id(chat_id: int) -> str | None:
    from src.repositories import notifications_telegram_repo

    if chat_id <= 0:
        return None
    link = notifications_telegram_repo().get_by_chat_id(chat_id)
    return link["user_id"] if link else None


def _generate_code() -> str:
    """Generate a cryptographically random numeric verification code.

    Uses `secrets.choice` (CSPRNG) rather than `random.choices` because
    pairing codes gate account linkage — a predictable PRNG output would
    let an attacker who scrapes one code recover the RNG state and predict
    others issued in the same process.
    """
    return "".join(secrets.choice(string.digits) for _ in range(config.CODE_LENGTH))


def create_verification_code(chat_id: int) -> str:
    from src.repositories import notifications_pending_code_repo

    repo = notifications_pending_code_repo()
    for _ in range(config.CODE_ISSUE_ATTEMPTS):
        code = _generate_code()
        if repo.create_code(code, chat_id, config.CODE_TTL_SECONDS):
            logger.info(f"Created verification code for chat_id {chat_id}")
            return code
    raise RuntimeError("could not issue a unique Telegram pairing code")


def link_account(user_id: str, code: str) -> int | None:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from src.repositories import notifications_telegram_repo

    coord = coordination()
    attempts_key = f"telegram-pair:attempts:{user_id}"
    if coord.incr(attempts_key, ttl_s=config.REDEEM_WINDOW_SECONDS) > config.MAX_REDEEM_ATTEMPTS:
        raise PairingThrottled(user_id)
    status, chat_id = notifications_telegram_repo().link_with_code(user_id, code, config.CODE_TTL_SECONDS)
    if status == "taken":
        raise ChatLinkedElsewhere(user_id)
    if status != "linked":
        return None
    try:
        coord.kv_delete(attempts_key)
    except CoordinationUnavailable:
        logger.warning("Could not clear the Telegram pairing attempt counter after a successful link")
    logger.info(f"Linked chat_id {chat_id}")
    return chat_id
