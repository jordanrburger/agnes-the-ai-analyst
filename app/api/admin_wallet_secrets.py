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
from src.repositories.wallet_pg import PurchasesInFlight
from src.wallet.chain import rpc_secret, rpc_url_set
from src.wallet.networks import BASE_SEPOLIA, NETWORK_KEYS, Network, network_for

KEY_SECRET = "wallet/operating_key"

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
    _admin: dict = Depends(require_admin),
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
