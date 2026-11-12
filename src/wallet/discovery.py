from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from src.repositories import wallet_repo
from src.wallet.networks import Network
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.units import atomic_to_usd

MAX_QUERY_WORDS = 10


@dataclass(frozen=True)
class Service:
    resource: str
    description: str
    method: str
    price_usd: str
    pay_to: str
    network: str
    scheme: str


def catalog_status() -> dict[str, Any] | None:
    return wallet_repo().x402_catalog_status()


def catalog_synced_at() -> datetime | None:
    status = catalog_status()
    return status["last_success_at"] if status else None


def discover(query: str, network: Network, max_price_atomic: int | None, limit: int) -> list[Service]:
    repo = wallet_repo()
    status = repo.x402_catalog_status()
    if not status or status["last_success_at"] is None:
        raise WalletRefused(Refusal.discovery_unavailable, "catalog not synced yet")
    words = (query or "").split()
    rows = repo.search_x402_services(network.caip2, network.usdc, words, max_price_atomic, limit)
    return [
        Service(
            resource=row["resource"],
            description=row["description"],
            method=row["method"],
            price_usd=atomic_to_usd(row["amount_atomic"]),
            pay_to=row["pay_to"],
            network=row["network"],
            scheme=row["scheme"],
        )
        for row in rows
    ]
