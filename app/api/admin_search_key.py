from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.artifacts.search_models import SECRET_NAME
from src.artifacts.search_models_check import check
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin/search", tags=["admin-search"])


class SearchKeyBody(BaseModel):
    value: str


class SearchKeyStatus(BaseModel):
    """Whether the search models' API key is stored. Never its value."""

    has_value: bool


class ModelVerdict(BaseModel):
    state: str
    detail: str
    model: str | None = None
    ms: int | None = None
    source: str | None = None
    returned_dimensions: int | None = None
    hint: str | None = None
    breaker: dict[str, Any] | None = None


class IndexVerdict(BaseModel):
    state: str
    detail: str
    chunks_total: int | None = None
    chunks_current_model: int | None = None
    chunks_to_embed: int | None = None
    artifacts_to_index: int | None = None
    artifacts_more: bool | None = None
    chunks_per_second: float | None = None
    estimated_hours: float | None = None


class SearchModelCheck(BaseModel):
    ready: bool
    embeddings: ModelVerdict
    reranker: ModelVerdict
    index: IndexVerdict


@router.get("/check", response_model=SearchModelCheck, response_model_exclude_none=True)
def check_search_models(throughput: bool = False, _admin: dict = Depends(require_admin)) -> SearchModelCheck:
    """Call the saved embedding and re-ranking models once with a fixed sample text and report what answered.

    With ``throughput=true`` it also embeds eight full-size chunks and reports chunks per second and the hours
    the collection chunks still to embed would take.
    """
    return SearchModelCheck(**check(throughput=throughput))


@router.get("/api-key", response_model=SearchKeyStatus)
def get_search_key_status(_admin: dict = Depends(require_admin)) -> SearchKeyStatus:
    """Whether the API key sent to the search embedding and re-ranking models is stored. Never the value."""
    return SearchKeyStatus(has_value=bool(system_secrets_repo().has(SECRET_NAME)))


@router.put("/api-key", response_model=SearchKeyStatus)
def set_search_key(body: SearchKeyBody, _admin: dict = Depends(require_super_admin)) -> SearchKeyStatus:
    """Store or rotate the search models' API key in the vault. Write-only; the next call sends it."""
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=400, detail="secret value required")
    try:
        system_secrets_repo().upsert(SECRET_NAME, value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    return SearchKeyStatus(has_value=True)


@router.delete("/api-key", status_code=204)
def clear_search_key(_admin: dict = Depends(require_super_admin)) -> None:
    """Clear the search models' API key; the models are then called without one."""
    system_secrets_repo().delete(SECRET_NAME)
