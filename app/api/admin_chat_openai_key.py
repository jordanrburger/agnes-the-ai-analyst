from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, SecretStr

from app.api.broker_openai import SECRET_NAME, require_native_agent_runtime
from app.auth.access import require_admin
from app.secrets_vault import VaultKeyInvalidError, VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.repositories import system_secrets_repo

router = APIRouter(
    prefix="/api/admin/chat/openai-key", tags=["admin"], dependencies=[Depends(require_native_agent_runtime)]
)


class OpenAIKeyBody(BaseModel):
    value: SecretStr = Field(json_schema_extra={"writeOnly": True})


class OpenAIKeyStatus(BaseModel):
    has_value: bool


@router.get("", response_model=OpenAIKeyStatus)
def key_status(user: dict = Depends(require_admin)) -> OpenAIKeyStatus:
    log_safe(user_id=user.get("id"), action="chat.openai_key.read", resource=SECRET_NAME)
    return OpenAIKeyStatus(has_value=system_secrets_repo().has(SECRET_NAME))


@router.put("", status_code=204)
def set_key(body: OpenAIKeyBody, user: dict = Depends(require_admin)) -> None:
    value = body.value.get_secret_value().strip()
    if not value or any(char.isspace() for char in value) or len(value) > 4096:
        raise HTTPException(422, detail={"code": "openai_key_invalid"})
    try:
        system_secrets_repo().upsert(SECRET_NAME, value)
    except (VaultKeyInvalidError, VaultKeyNotConfiguredError):
        raise HTTPException(409, detail={"code": "vault_key_unavailable"}) from None
    log_safe(user_id=user.get("id"), action="chat.openai_key.update", resource=SECRET_NAME)


@router.delete("", status_code=204)
def clear_key(user: dict = Depends(require_admin)) -> None:
    system_secrets_repo().delete(SECRET_NAME)
    log_safe(user_id=user.get("id"), action="chat.openai_key.update", resource=SECRET_NAME)
