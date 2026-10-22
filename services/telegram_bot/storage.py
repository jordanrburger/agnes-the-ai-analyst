import logging
import secrets
import string

from . import config

logger = logging.getLogger(__name__)


class PairingThrottled(Exception):
    pass


def username_to_email(username: str, domain_suffix: str) -> str:
    if domain_suffix:
        return f"{username}@{domain_suffix}"
    return username


def email_to_username(email: str, domain_suffix: str) -> str:
    if domain_suffix:
        local, sep, domain = email.rpartition("@")
        if sep and domain.lower() == domain_suffix.lower():
            return local
    return email


def _active_user(user: dict | None) -> dict | None:
    if not user or user.get("active") is False:
        return None
    return user


def get_chat_id(username: str, domain_suffix: str) -> int | None:
    from src.repositories import notifications_telegram_repo, users_repo

    user = _active_user(users_repo().get_by_email(username_to_email(username, domain_suffix)))
    if not user:
        return None
    link = notifications_telegram_repo().get_link(user["id"])
    if not link:
        return None
    return int(link["chat_id"])


def get_username_by_chat_id(chat_id: int, domain_suffix: str) -> str | None:
    from src.repositories import notifications_telegram_repo, users_repo

    link = notifications_telegram_repo().get_by_chat_id(chat_id)
    if not link:
        return None
    user = _active_user(users_repo().get_by_id(link["user_id"]))
    if not user or not user.get("email"):
        return None
    return email_to_username(user["email"], domain_suffix)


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
    code = _generate_code()
    while not repo.create_code(code, chat_id):
        code = _generate_code()
    logger.info(f"Created verification code for chat_id {chat_id}")
    return code


def redeem_verification_code(user_id: str, code: str) -> int | None:
    from app.coordination.factory import coordination
    from src.repositories import notifications_pending_code_repo

    coord = coordination()
    attempts_key = f"telegram-pair:attempts:{user_id}"
    if coord.incr(attempts_key, ttl_s=config.REDEEM_WINDOW_SECONDS) > config.MAX_REDEEM_ATTEMPTS:
        raise PairingThrottled(user_id)
    row = notifications_pending_code_repo().verify_code(code, config.CODE_TTL_SECONDS)
    if row is None:
        return None
    coord.kv_delete(attempts_key)
    logger.info(f"Verified code for chat_id {row['chat_id']}")
    return int(row["chat_id"])
