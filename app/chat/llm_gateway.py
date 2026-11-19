from __future__ import annotations

import logging
from dataclasses import dataclass
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

PROVIDER = "gateway"
SWITCH = "chat_llm_gateway"
KEY_SECRET = "chat/llm_gateway/api_key"
BASE_URL_FIELD = "chat.llm.gateway.base_url"
PROVIDER_FIELD = "chat.llm.gateway.provider"
ANTHROPIC_URL_KEY = "anthropic_base_url"
SET_KEY_COMMAND = "agnes admin ai-key set --chat-gateway"


class ChatGatewayUnavailable(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ChatGateway:
    base_url: str
    api_key: str
    provider: str = ""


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


def configured_provider(llm: object = None) -> str:
    if llm is None:
        from app.instance_config import get_value

        llm = get_value("chat", "llm", default={})
    gateway = llm.get("gateway") if isinstance(llm, dict) else None
    value = gateway.get("provider") if isinstance(gateway, dict) else None
    return value.strip() if isinstance(value, str) else ""


def named_gateway_url(name: str, ai_config: object = None) -> str:
    if ai_config is None:
        from app.instance_config import get_value

        ai_config = get_value("ai", default={})
    from connectors.llm.providers import named_providers

    provider = named_providers(ai_config if isinstance(ai_config, dict) else {}).get(name)
    if provider is None or provider.kind != "openai_compat":
        return ""
    value = provider.settings.get(ANTHROPIC_URL_KEY)
    return value.strip() if isinstance(value, str) else ""


def named_gateway_field(name: str) -> str:
    return f"ai.providers.{name}.{ANTHROPIC_URL_KEY}"


def saved_provider() -> str:
    from app.instance_config import get_value

    llm = get_value("chat", "llm", default={})
    value = llm.get("provider") if isinstance(llm, dict) else None
    return value.strip().lower() if isinstance(value, str) else ""


def base_url_problem(base_url: object, field: str = BASE_URL_FIELD) -> str | None:
    if not isinstance(base_url, str) or not base_url.strip():
        return f"{field} is not set"
    try:
        parsed = urlparse(base_url.strip())
        _ = parsed.port
    except ValueError:
        return f"{field} is not a valid URL"
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return f"{field} must be an http or https URL"
    if parsed.username or parsed.password:
        return f"{field} cannot carry a user name or password; the gateway's key lives in the vault"
    if parsed.query or parsed.fragment:
        return f"{field} cannot carry a query or a fragment; it is the address before /v1/messages"
    return None


def host_allowed(base_url: str) -> bool:
    from src.orchestrator_security import is_llm_base_url_host_allowed

    return is_llm_base_url_host_allowed(base_url)


def key_set(name: str = "") -> bool:
    secret = _key_secret(name)
    try:
        from src.repositories import system_secrets_repo

        return bool(system_secrets_repo().has(secret))
    except Exception:
        logger.warning("could not check the chat gateway key in the vault", exc_info=True)
        return False


def _key_secret(name: str) -> str:
    if not name:
        return KEY_SECRET
    from connectors.llm.providers import provider_key_secret

    return provider_key_secret(name)


def _read_key(name: str = "") -> str:
    from src.repositories import system_secrets_repo

    value = system_secrets_repo().get(_key_secret(name))
    return value.strip() if isinstance(value, str) else ""


def resolve() -> ChatGateway:
    if not gateway_enabled():
        raise ChatGatewayUnavailable(
            "chat_llm_gateway_disabled",
            f"chat.llm.provider is {PROVIDER} but the {SWITCH} switch is off",
        )
    name = configured_provider()
    if name:
        base_url = named_gateway_url(name)
        field = named_gateway_field(name)
        if not base_url:
            raise ChatGatewayUnavailable(
                "chat_llm_gateway_unconfigured",
                f"{PROVIDER_FIELD} names {name}, which is not an openai_compat AI provider with {field} set",
            )
        set_key = f"agnes admin ai-key set --provider {name}"
        key_label = f"the AI provider {name}"
    else:
        base_url = configured_base_url()
        field = BASE_URL_FIELD
        set_key = SET_KEY_COMMAND
        key_label = "the chat gateway"
    problem = base_url_problem(base_url, field)
    if problem:
        raise ChatGatewayUnavailable("chat_llm_gateway_unconfigured", problem)
    if not host_allowed(base_url):
        raise ChatGatewayUnavailable(
            "chat_llm_gateway_host_not_allowed",
            f"the {field} host is not on AGNES_LLM_BASE_URL_HOST_ALLOWLIST",
        )
    key = _read_key(name)
    if not key:
        raise ChatGatewayUnavailable(
            "chat_llm_gateway_key_missing",
            f"{key_label} has no key in the vault; set it with `{set_key}`",
        )
    return ChatGateway(base_url=base_url.rstrip("/"), api_key=key, provider=name)


def readiness() -> dict[str, bool]:
    name = configured_provider()
    if name:
        base_url = named_gateway_url(name)
        field = named_gateway_field(name)
    else:
        base_url = configured_base_url()
        field = BASE_URL_FIELD
    return {
        "switch": gateway_enabled(),
        "base_url": base_url_problem(base_url, field) is None and host_allowed(base_url),
        "key": key_set(name),
    }
