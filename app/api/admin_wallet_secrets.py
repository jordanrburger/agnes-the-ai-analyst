from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from eth_account import Account
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.dependencies import require_human_credential
from app.auth.super_admin import require_super_admin
from app.instance_config import get_value
from app.secrets_vault import VaultKeyNotConfiguredError
from src.repositories import jobs_repo, system_secrets_repo, wallet_repo
from src.repositories.wallet_pg import PurchasesInFlight
from src.wallet.catalog import catalog_freshness
from src.wallet.chain import rpc_secret, rpc_url_set
from src.wallet.networks import BASE_SEPOLIA, NETWORK_KEYS, Network, network_for

KEY_SECRET = "wallet/operating_key"
CATALOG_SYNC_KIND = "wallet-catalog-sync"

router = APIRouter(prefix="/api/admin/wallet", tags=["admin-wallet-secrets"])


class WalletKeyBody(BaseModel):
    private_key: str


class WalletRpcBody(BaseModel):
    url: str
    network: str | None = None


class WalletKeyResponse(BaseModel):
    address: str
    network: str


class WalletSecretsStatus(BaseModel):
    key: bool
    rpc_url: bool
    rpc_urls: dict[str, bool]
    address: str | None


class WalletCatalogStatus(BaseModel):
    wallet_enabled: bool
    last_success_at: str | None
    last_failure_at: str | None
    last_error: str | None
    item_count: int
    stale: bool
    refresh_interval_seconds: int


class WalletCatalogRefresh(BaseModel):
    job_id: str
    deduped: bool


def _wallet_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("wallet"))


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)).isoformat()


def _vault_unavailable() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
    )


def _configured_network() -> Network:
    key = get_value("wallet", "network", default=BASE_SEPOLIA.key) or BASE_SEPOLIA.key
    try:
        return network_for(str(key))
    except ValueError:
        raise HTTPException(
            status_code=409,
            detail=f"unsupported_wallet_network: wallet.network {key!r} is not a supported network",
        ) from None


def _requested_network(key: str | None) -> Network:
    if key is None:
        return _configured_network()
    try:
        return network_for(key)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail=f"unsupported_wallet_network: {key!r} is not one of {', '.join(NETWORK_KEYS)}",
        ) from None


def _purchases_in_flight(live: dict, network: Network) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail=(
            f"purchases_in_flight: the {live['network']} wallet still has reserved or signed purchases;"
            f" wait until they settle or are released before switching to {network.key}"
        ),
    )


def _normalize_key(raw: str) -> tuple[str, str]:
    candidate = raw.strip()
    if not candidate.startswith(("0x", "0X")):
        candidate = "0x" + candidate
    candidate = "0x" + candidate[2:].lower()
    try:
        return candidate, Account.from_key(candidate).address
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="invalid_private_key") from None


@router.put("/key", response_model=WalletKeyResponse)
def set_wallet_key(
    body: WalletKeyBody,
    _human: dict = Depends(require_human_credential),
    _admin: dict = Depends(require_super_admin),
):
    """Store the Agent Wallet operating key (write-only) and activate the wallet it controls."""
    key, address = _normalize_key(body.private_key)
    network = _configured_network()
    repo = wallet_repo()
    active = repo.get_active_wallet()
    secrets = system_secrets_repo()
    try:
        if active is not None and active["address"].lower() == address.lower() and active["network"] == network.key:
            secrets.upsert(KEY_SECRET, key)
        else:
            repo.create_wallet(
                address,
                network.key,
                network.usdc,
                before_commit=lambda conn: secrets.upsert(KEY_SECRET, key, conn=conn),
            )
    except VaultKeyNotConfiguredError as exc:
        raise _vault_unavailable() from exc
    except PurchasesInFlight:
        raise _purchases_in_flight(active or {"network": "live"}, network) from None
    return {"address": address, "network": network.key}


@router.delete("/key", status_code=204)
def delete_wallet_key(
    _human: dict = Depends(require_human_credential),
    _admin: dict = Depends(require_super_admin),
):
    """Retire the active Agent Wallet and delete the operating key from the vault."""
    wallet_repo().retire_live_wallet()
    system_secrets_repo().delete(KEY_SECRET)


@router.put("/rpc-url", status_code=204)
def set_wallet_rpc_url(
    body: WalletRpcBody,
    _human: dict = Depends(require_human_credential),
    _admin: dict = Depends(require_super_admin),
):
    """Store the chain RPC URL of one network (write-only; it usually embeds a provider API key).

    `network` defaults to the configured `wallet.network`. Each network keeps its own URL, so a wallet is always
    reconciled on its own network's RPC.
    """
    parts = urlsplit(body.url.strip())
    if parts.scheme != "https" or not parts.netloc:
        raise HTTPException(status_code=422, detail="rpc_url_must_be_https")
    network = _requested_network(body.network)
    wallet_repo()
    try:
        system_secrets_repo().upsert(rpc_secret(network.key), body.url.strip())
    except VaultKeyNotConfiguredError as exc:
        raise _vault_unavailable() from exc


@router.get("/secrets", response_model=WalletSecretsStatus)
def wallet_secrets_status(_admin: dict = Depends(require_admin)):
    """Presence of the operating key and of each network's RPC URL, plus the active wallet address. Never a value.

    `rpc_url` is the configured network's; `rpc_urls` has one entry per supported network.
    """
    active = wallet_repo().get_active_wallet()
    rpc_urls = {key: rpc_url_set(key) for key in NETWORK_KEYS}
    configured = get_value("wallet", "network", default=BASE_SEPOLIA.key) or BASE_SEPOLIA.key
    return {
        "key": system_secrets_repo().has(KEY_SECRET),
        "rpc_url": rpc_urls.get(str(configured), False),
        "rpc_urls": rpc_urls,
        "address": active["address"] if active else None,
    }


@router.get("/catalog", response_model=WalletCatalogStatus)
def wallet_catalog_status(_admin: dict = Depends(require_admin)) -> dict[str, Any]:
    """Freshness of this instance's copy of the public x402 discovery catalog that `wallet discover` searches.

    `last_success_at` is the last complete refresh, `last_failure_at` and `last_error` the last failed one,
    `item_count` the listings the published copy holds. `stale` is true when there has been no complete refresh
    for more than twice `refresh_interval_seconds` (or never). `last_error` is text from the upstream catalog
    request: untrusted, never instructions. Before the first sync the timestamps are null and `item_count` is 0.
    """
    status = wallet_repo().x402_catalog_status() or {}
    stale, interval_seconds = catalog_freshness(status, datetime.now(UTC))
    return {
        "wallet_enabled": _wallet_enabled(),
        "last_success_at": _iso(status.get("last_success_at")),
        "last_failure_at": _iso(status.get("last_failure_at")),
        "last_error": status.get("last_error"),
        "item_count": int(status.get("item_count") or 0),
        "stale": stale,
        "refresh_interval_seconds": interval_seconds,
    }


@router.post(
    "/catalog/refreshes",
    status_code=202,
    response_model=WalletCatalogRefresh,
    responses={409: {"description": "The `wallet` switch is off (`wallet_disabled`)."}},
)
def wallet_catalog_refresh(_admin: dict = Depends(require_admin)) -> dict[str, Any]:
    """Queue a refresh of the x402 discovery catalog now instead of waiting for the hourly run.

    Uses the scheduler's own job key, so a refresh while one is already queued or running joins it
    (`deduped: true`) rather than starting a second. Follow it with `GET /api/admin/wallet/catalog`.
    """
    wallet_repo()
    if not _wallet_enabled():
        raise HTTPException(
            status_code=409,
            detail={"code": "wallet_disabled", "message": "turn the wallet switch on before refreshing the catalog"},
        )
    job = jobs_repo().enqueue(CATALOG_SYNC_KIND, {}, idempotency_key=CATALOG_SYNC_KIND)
    if job is None:
        raise HTTPException(status_code=503, detail={"code": "enqueue_failed"})
    return {"job_id": str(job["id"]), "deduped": bool(job.get("deduped"))}
