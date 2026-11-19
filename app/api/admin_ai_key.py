from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.chat.llm_gateway import KEY_SECRET as CHAT_GATEWAY_KEY_SECRET
from app.chat.llm_gateway import PROVIDER as CHAT_GATEWAY_PROVIDER
from app.chat.llm_gateway import gateway_enabled
from app.secrets_vault import VaultKeyInvalidError, VaultKeyNotConfiguredError
from connectors.llm.providers import PROVIDER_NAME, provider_key_secret
from connectors.llm.routing import routing_enabled
from src.audit_helpers import log_safe
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin/ai", tags=["admin"])

AI_KEY_SECRET = "ai/api_key"
CHAT_GATEWAY = "chat.llm.gateway"


class AiKeyBody(BaseModel):
    value: str


class AiKeyStatus(BaseModel):
    """Whether an AI key is saved from the admin page. Never the key itself."""

    set: bool


class ProviderKeyStatus(BaseModel):
    """Whether a named provider's key is saved, and whether `ai.providers` names it. Never the key itself."""

    set: bool
    configured: bool


def _vault_unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "error": "vault_key_invalid" if isinstance(exc, VaultKeyInvalidError) else "vault_key_not_configured",
            "hint": "The server's secrets key is missing or misconfigured, so the AI key can't be stored. "
            "Ask whoever runs the server to set AGNES_VAULT_KEY.",
        },
    )


@router.get("/key", response_model=AiKeyStatus)
async def ai_key_status(admin: dict = Depends(require_admin)) -> AiKeyStatus:
    """Whether the AI features have a key saved from the admin page."""
    present = system_secrets_repo().has(AI_KEY_SECRET)
    log_safe(user_id=admin.get("id"), action="ai.key.read", resource="ai")
    return AiKeyStatus(set=present)


@router.put("/key", status_code=204)
def set_ai_key(body: AiKeyBody, admin: dict = Depends(require_super_admin)) -> None:
    """Store the AI key in the secrets vault. The AI features use it on their next call, ahead of
    any `ai.api_key` in the configuration."""
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=422, detail="no key provided")
    try:
        system_secrets_repo().upsert(AI_KEY_SECRET, value)
    except (VaultKeyInvalidError, VaultKeyNotConfiguredError) as exc:
        raise _vault_unavailable(exc) from exc
    log_safe(user_id=admin.get("id"), action="ai.key.update", resource="ai", params={"changed": ["api_key"]})


@router.delete("/key", status_code=204)
def remove_ai_key(admin: dict = Depends(require_super_admin)) -> None:
    """Remove the AI key saved from the admin page. The `ai.api_key` in the configuration, if any,
    takes over."""
    system_secrets_repo().delete(AI_KEY_SECRET)
    log_safe(user_id=admin.get("id"), action="ai.key.update", resource="ai", params={"removed": ["api_key"]})


def _chat_gateway_provider(name: str) -> bool:
    from app.chat.llm_gateway import configured_provider, gateway_enabled

    return bool(name) and configured_provider() == name and gateway_enabled()


def _routing_provider(name: str) -> str:
    if not routing_enabled() and not _chat_gateway_provider(name):
        raise HTTPException(status_code=404, detail={"code": "llm_model_routing_disabled", "message": "Not found"})
    if not PROVIDER_NAME.fullmatch(name):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "bad_provider_name",
                "message": "A named provider's name starts with a lowercase letter and has at most 32 lowercase "
                "letters, digits, dashes and underscores.",
            },
        )
    return name


def _provider_configured(name: str) -> bool:
    from app.instance_config import get_value

    providers = get_value("ai", "providers", default=None)
    return isinstance(providers, dict) and name in providers


@router.get("/providers/{name}/key", response_model=ProviderKeyStatus)
def provider_key_status(name: str, admin: dict = Depends(require_admin)) -> ProviderKeyStatus:
    """Whether a named provider has its own key saved, and whether `ai.providers` names it. Only while the
    llm_model_routing switch is on."""
    name = _routing_provider(name)
    present = system_secrets_repo().has(provider_key_secret(name))
    log_safe(user_id=admin.get("id"), action="ai.key.read", resource="ai", params={"provider": name})
    return ProviderKeyStatus(set=present, configured=_provider_configured(name))


@router.put("/providers/{name}/key", status_code=204)
def set_provider_key(name: str, body: AiKeyBody, admin: dict = Depends(require_super_admin)) -> None:
    """Store a named provider's key in the secrets vault. Calls routed to that provider use it on their next
    call; no other provider ever does, and the provider never uses the instance's own AI key. Only while the
    llm_model_routing switch is on."""
    name = _routing_provider(name)
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=422, detail="no key provided")
    try:
        system_secrets_repo().upsert(provider_key_secret(name), value)
    except (VaultKeyInvalidError, VaultKeyNotConfiguredError) as exc:
        raise _vault_unavailable(exc) from exc
    log_safe(
        user_id=admin.get("id"),
        action="ai.key.update",
        resource="ai",
        params={"provider": name, "changed": ["api_key"]},
    )


@router.delete("/providers/{name}/key", status_code=204)
def remove_provider_key(name: str, admin: dict = Depends(require_super_admin)) -> None:
    """Remove a named provider's key. Calls routed to that provider fail until a key is set again. Only while the
    llm_model_routing switch is on."""
    name = _routing_provider(name)
    system_secrets_repo().delete(provider_key_secret(name))
    log_safe(
        user_id=admin.get("id"),
        action="ai.key.update",
        resource="ai",
        params={"provider": name, "removed": ["api_key"]},
    )


class ChatGatewayKeyStatus(BaseModel):
    """Whether chat's LLM gateway has its key saved, and whether `chat.llm.provider` is `gateway`. Never the key
    itself."""

    set: bool
    configured: bool


def _chat_gateway_switch_on() -> None:
    if not gateway_enabled():
        raise HTTPException(status_code=404, detail={"code": "chat_llm_gateway_disabled", "message": "Not found"})


def _chat_gateway_configured() -> bool:
    from app.instance_config import get_value

    llm = get_value("chat", "llm", default={})
    return isinstance(llm, dict) and str(llm.get("provider") or "").strip().lower() == CHAT_GATEWAY_PROVIDER


@router.get("/chat-gateway/key", response_model=ChatGatewayKeyStatus)
def chat_gateway_key_status(admin: dict = Depends(require_admin)) -> ChatGatewayKeyStatus:
    """Whether chat's LLM gateway (`chat.llm.provider: gateway`) has its key saved, and whether the configuration
    uses the gateway. Only while the chat_llm_gateway switch is on."""
    _chat_gateway_switch_on()
    present = system_secrets_repo().has(CHAT_GATEWAY_KEY_SECRET)
    log_safe(user_id=admin.get("id"), action="ai.key.read", resource=CHAT_GATEWAY)
    return ChatGatewayKeyStatus(set=present, configured=_chat_gateway_configured())


@router.put("/chat-gateway/key", status_code=204)
def set_chat_gateway_key(body: AiKeyBody, admin: dict = Depends(require_super_admin)) -> None:
    """Store the key chat sends to its LLM gateway. Chat uses it on its next call, and no other AI provider ever
    does. Only while the chat_llm_gateway switch is on."""
    _chat_gateway_switch_on()
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=422, detail="no key provided")
    try:
        system_secrets_repo().upsert(CHAT_GATEWAY_KEY_SECRET, value)
    except (VaultKeyInvalidError, VaultKeyNotConfiguredError) as exc:
        raise _vault_unavailable(exc) from exc
    log_safe(
        user_id=admin.get("id"),
        action="ai.key.update",
        resource=CHAT_GATEWAY,
        params={"changed": ["api_key"]},
    )


@router.delete("/chat-gateway/key", status_code=204)
def remove_chat_gateway_key(admin: dict = Depends(require_super_admin)) -> None:
    """Remove the chat gateway's key. Chat on the gateway fails until a key is set again; it never falls back to
    another key. Only while the chat_llm_gateway switch is on."""
    _chat_gateway_switch_on()
    system_secrets_repo().delete(CHAT_GATEWAY_KEY_SECRET)
    log_safe(
        user_id=admin.get("id"),
        action="ai.key.update",
        resource=CHAT_GATEWAY,
        params={"removed": ["api_key"]},
    )
