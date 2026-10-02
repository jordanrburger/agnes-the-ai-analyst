from __future__ import annotations

from urllib.parse import urlsplit

from eth_account import Account
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.dependencies import require_human_credential
from app.instance_config import get_value
from app.secrets_vault import VaultKeyNotConfiguredError
from src.repositories import system_secrets_repo, wallet_repo
from src.wallet.networks import BASE_SEPOLIA, Network, network_for

KEY_SECRET = "wallet/operating_key"
RPC_SECRET = "wallet/rpc_url"

router = APIRouter(prefix="/api/admin/wallet", tags=["admin-wallet-secrets"])


class WalletKeyBody(BaseModel):
    private_key: str


class WalletRpcBody(BaseModel):
    url: str


class WalletKeyResponse(BaseModel):
    address: str
    network: str


class WalletSecretsStatus(BaseModel):
    key: bool
    rpc_url: bool
    address: str | None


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
    _admin: dict = Depends(require_admin),
):
    """Store the Agent Wallet operating key (write-only) and activate the wallet it controls."""
    key, address = _normalize_key(body.private_key)
    network = _configured_network()
    repo = wallet_repo()
    try:
        system_secrets_repo().upsert(KEY_SECRET, key)
    except VaultKeyNotConfiguredError as exc:
        raise _vault_unavailable() from exc
    active = repo.get_active_wallet()
    if active is None or active["address"].lower() != address.lower() or active["network"] != network.key:
        repo.create_wallet(address, network.key, network.usdc)
    return {"address": address, "network": network.key}


@router.delete("/key", status_code=204)
def delete_wallet_key(
    _human: dict = Depends(require_human_credential),
    _admin: dict = Depends(require_admin),
):
    """Retire the active Agent Wallet and delete the operating key from the vault."""
    wallet_repo().retire_live_wallet()
    system_secrets_repo().delete(KEY_SECRET)


@router.put("/rpc-url", status_code=204)
def set_wallet_rpc_url(
    body: WalletRpcBody,
    _human: dict = Depends(require_human_credential),
    _admin: dict = Depends(require_admin),
):
    """Store the chain RPC URL (write-only; it usually embeds a provider API key)."""
    parts = urlsplit(body.url.strip())
    if parts.scheme != "https" or not parts.netloc:
        raise HTTPException(status_code=422, detail="rpc_url_must_be_https")
    wallet_repo()
    try:
        system_secrets_repo().upsert(RPC_SECRET, body.url.strip())
    except VaultKeyNotConfiguredError as exc:
        raise _vault_unavailable() from exc


@router.get("/secrets", response_model=WalletSecretsStatus)
def wallet_secrets_status(_admin: dict = Depends(require_admin)):
    """Presence of the operating key and RPC URL, plus the active wallet address. Never a value."""
    active = wallet_repo().get_active_wallet()
    secrets = system_secrets_repo()
    return {
        "key": secrets.has(KEY_SECRET),
        "rpc_url": secrets.has(RPC_SECRET),
        "address": active["address"] if active else None,
    }
