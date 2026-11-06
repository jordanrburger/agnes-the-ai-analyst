from __future__ import annotations

import logging
from dataclasses import dataclass
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

PROVIDER = "gateway"
SWITCH = "chat_llm_gateway"
KEY_SECRET = "chat/llm_gateway/api_key"
BASE_URL_FIELD = "chat.llm.gateway.base_url"
SET_KEY_COMMAND = "agnes admin ai-key set --chat-gateway"


class ChatGatewayUnavailable(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ChatGateway:
    base_url: str
    api_key: str


def gateway_enabled() -> bool:
    try:
        from app.switches import switch_value

        return bool(switch_value(SWITCH))
    except Exception:
        logger.warning("could not read the %s switch, treating it as off", SWITCH, exc_info=True)
        return False


def configured_base_url(llm: object = None) -> str:
    if llm is None:
        from app.instance_config import get_value

        llm = get_value("chat", "llm", default={})
    gateway = llm.get("gateway") if isinstance(llm, dict) else None
    value = gateway.get("base_url") if isinstance(gateway, dict) else None
    return value.strip() if isinstance(value, str) else ""


def saved_provider() -> str:
    from app.instance_config import get_value

    llm = get_value("chat", "llm", default={})
    value = llm.get("provider") if isinstance(llm, dict) else None
    return value.strip().lower() if isinstance(value, str) else ""


def base_url_problem(base_url: object) -> str | None:
    if not isinstance(base_url, str) or not base_url.strip():
        return f"{BASE_URL_FIELD} is not set"
    try:
        parsed = urlparse(base_url.strip())
        _ = parsed.port
    except ValueError:
        return f"{BASE_URL_FIELD} is not a valid URL"
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return f"{BASE_URL_FIELD} must be an http or https URL"
    if parsed.username or parsed.password:
        return f"{BASE_URL_FIELD} cannot carry a user name or password; the gateway's key lives in the vault"
    if parsed.query or parsed.fragment:
        return f"{BASE_URL_FIELD} cannot carry a query or a fragment; it is the address before /v1/messages"
    return None


def host_allowed(base_url: str) -> bool:
    from src.orchestrator_security import is_llm_base_url_host_allowed

    return is_llm_base_url_host_allowed(base_url)


def key_set() -> bool:
    try:
        from src.repositories import system_secrets_repo

        return bool(system_secrets_repo().has(KEY_SECRET))
    except Exception:
        logger.warning("could not check the chat gateway key in the vault", exc_info=True)
        return False


def _read_key() -> str:
    from src.repositories import system_secrets_repo

    value = system_secrets_repo().get(KEY_SECRET)
    return value.strip() if isinstance(value, str) else ""


def resolve() -> ChatGateway:
    if not gateway_enabled():
        raise ChatGatewayUnavailable(
            "chat_llm_gateway_disabled",
            f"chat.llm.provider is {PROVIDER} but the {SWITCH} switch is off",
        )
    base_url = configured_base_url()
    problem = base_url_problem(base_url)
    if problem:
        raise ChatGatewayUnavailable("chat_llm_gateway_unconfigured", problem)
    if not host_allowed(base_url):
        raise ChatGatewayUnavailable(
            "chat_llm_gateway_host_not_allowed",
            f"the {BASE_URL_FIELD} host is not on AGNES_LLM_BASE_URL_HOST_ALLOWLIST",
        )
    key = _read_key()
    if not key:
        raise ChatGatewayUnavailable(
            "chat_llm_gateway_key_missing",
            f"the chat gateway has no key in the vault; set it with `{SET_KEY_COMMAND}`",
        )
    return ChatGateway(base_url=base_url.rstrip("/"), api_key=key)


def readiness() -> dict[str, bool]:
    base_url = configured_base_url()
    return {
        "switch": gateway_enabled(),
        "base_url": base_url_problem(base_url) is None and host_allowed(base_url),
        "key": key_set(),
    }
